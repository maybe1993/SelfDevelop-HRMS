"""新审批流程退回时，按实际走过的步骤重新送审。实例在调用前已加锁。"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.approval import FlowActionLog, FlowNodeInstance
from app.services import approval_canvas_runtime as canvas
from app.services.approval_handling import RETIRED, plan_for
from app.services.approval_due_reminders import due_reminder_schedule


async def approval_group(db, inst, node):
    round_suffix = ":" + node.dedup_key.rsplit(":", 1)[-1]
    return list(await db.scalars(select(FlowNodeInstance).where(
        FlowNodeInstance.instance_id == inst.id,
        FlowNodeInstance.node_key == node.node_key,
        FlowNodeInstance.status.not_in(RETIRED),
        FlowNodeInstance.dedup_key.endswith(round_suffix),
    ).order_by(FlowNodeInstance.id)))


def record_route(db, inst, node, actor_id, action, comment):
    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=node.id, node_key=node.node_key,
        actor_id=actor_id, action=action, comment=comment, form_snapshot={},
        template_version_id=inst.template_version_id, created_at=datetime.now(timezone.utc),
    ))


async def reopen_group(db, inst, original):
    """沿用原来这一组的审批人，生成有独立编号的新待办，保留每张旧票。"""
    reopened = []
    for row in original:
        if row.status in RETIRED:
            continue
        plan = plan_for(row)
        plan["index"] = 0
        plan["origin"] = plan.get("origin", row.id)
        reopened.append(FlowNodeInstance(
            instance_id=inst.id, node_key=row.node_key, node_type=row.node_type, name=row.name,
            assignee_id=plan["people"][0], need_all_or=row.need_all_or, min_approvals=row.min_approvals,
            status="pending", handling_plan=plan,
            dedup_key=f"{inst.id}:{row.node_key}:re:{row.id}:{inst.action_count}",
            **due_reminder_schedule(row.node_type, row.due_reminder, plan['people'][0]),
        ))
    db.add_all(reopened)
    await db.flush()
    return reopened


def save_routes(inst, routes):
    inst.canvas_progress = {**(inst.canvas_progress or {}), "review_routes": routes}


async def return_to_previous(db, inst, node, group, definition, actor_id, *, force_previous=False, force_applicant=False):
    """第一次人工审批或明确退发起人时交还员工，其余直接退给上一步。"""
    from app.api.deps import NotFound
    step = next((step for step in (definition or {}).get("nodes", []) if isinstance(step, dict)
                 and (step.get("id") or step.get("key")) == node.node_key), None)
    if not step:
        raise NotFound("找不到本步骤对应的原审批设置，请联系审批管理员核对。")
    previous = []
    is_canvas = canvas.is_canvas_definition(definition)
    if not force_applicant and (force_previous or step.get("reject_strategy", inst.reject_strategy) == "to_previous"):
        if is_canvas:
            previous = await canvas.previous_approval_groups(db, inst, node, definition)
        else:
            previous = await legacy_predecessor(db, inst, node)
    if not previous:
        inst.canvas_progress = {"applicant_restart": True}
        for task in await db.scalars(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == inst.id, FlowNodeInstance.status == "pending",
        )):
            task.status = "cancelled"
        record_route(db, inst, node, actor_id, "return_applicant", "已退回发起人，可修改后重新提交。")
        return False

    for task in group:
        if task.status == "pending":
            task.status = "cancelled"
    if is_canvas:
        canvas.hold_canvas_group(inst, group)
    routes = list((inst.canvas_progress or {}).get("review_routes", []))
    # 两条并行分支都退给同一步时，共用该步当前的重审待办。
    waiting = {key for route in routes for key in route["waiting"]}
    paused = {route["step"] for route in routes}
    reopened = []
    previous_keys = []
    for prior_group in previous:
        key = prior_group[0].node_key
        previous_keys.append(key)
        if key not in waiting and key not in paused:
            reopened.append(await reopen_group(db, inst, prior_group))
    if reopened and is_canvas:
        canvas.reopen_canvas_groups(inst, reopened)
    routes.append({"step": node.node_key, "original_task": node.id, "waiting": previous_keys})
    save_routes(inst, routes)
    if not is_canvas and reopened:
        inst.current_node_key = reopened[0][0].node_key
    names = "、".join(prior[0].name for prior in previous)
    record_route(db, inst, node, actor_id, "return_previous", f"已退回「{names}」重新审批。")
    return True


async def resume_returned_steps(db, inst, group, actor_id):
    """全部上一步复核通过后，才让退回的步骤重新投票。"""
    key = group[0].node_key
    routes = inst.canvas_progress.get("review_routes", [])
    if not any(key in route["waiting"] for route in routes):
        return False

    is_canvas = inst.canvas_progress.get("version") == 2
    if is_canvas:
        canvas.mark_canvas_group_reviewed(inst, group)
    still_waiting = []
    reopen = []
    for route in routes:
        remaining = [waiting for waiting in route["waiting"] if waiting != key]
        if remaining:
            still_waiting.append({**route, "waiting": remaining})
            continue
        original = await db.scalar(select(FlowNodeInstance).where(
            FlowNodeInstance.id == route["original_task"], FlowNodeInstance.instance_id == inst.id,
        ))
        rows = await approval_group(db, inst, original)
        reopen.append(await reopen_group(db, inst, rows))
        record_route(db, inst, original, actor_id, "review_again", f"已重新送交「{original.name}」审批。")
    if reopen and is_canvas:
        canvas.reopen_canvas_groups(inst, reopen)
    save_routes(inst, still_waiting)
    if not is_canvas and reopen:
        inst.current_node_key = reopen[0][0].node_key
    return True


async def legacy_predecessor(db, inst, node):
    """旧待办编号末尾保存了生成它的办理次数，按同一实例当次的实际审批记录找上一组。"""
    from app.api.deps import NotFound
    origin_id = plan_for(node).get("origin")
    if origin_id:
        node = await db.scalar(select(FlowNodeInstance).where(
            FlowNodeInstance.id == origin_id, FlowNodeInstance.instance_id == inst.id))
    turn = node.dedup_key.rsplit(":", 1)[-1] if node else ""
    if not turn.isascii() or not turn.isdigit():
        raise NotFound("这份旧单缺少完整的上一步记录，请核对办理历史后选择转交。")
    if int(turn) == 0:
        return []
    history = list(await db.scalars(select(FlowActionLog).where(
        FlowActionLog.instance_id == inst.id, FlowActionLog.action.in_(("approve", "reject", "resubmit"))
    ).order_by(FlowActionLog.id).limit(int(turn))))
    if len(history) != int(turn):
        raise NotFound("这份旧单的上一步记录不完整，请核对办理历史后选择转交。")
    event = history[-1]
    if event.action == "resubmit":
        return []
    prior = await db.scalar(select(FlowNodeInstance).where(
        FlowNodeInstance.id == event.node_instance_id, FlowNodeInstance.instance_id == inst.id))
    if event.action != "approve" or not prior:
        raise NotFound("这份旧单找不到生成当前待办的审批记录，请核对后选择转交。")
    return [await approval_group(db, inst, prior)]
