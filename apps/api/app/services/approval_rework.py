"""新审批流程退回时，按实际走过的步骤重新送审。实例在调用前已加锁。"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.approval import FlowActionLog, FlowNodeInstance
from app.services import approval_canvas_runtime as canvas


async def approval_group(db, inst, node):
    round_suffix = ":" + node.dedup_key.rsplit(":", 1)[-1]
    return list(await db.scalars(select(FlowNodeInstance).where(
        FlowNodeInstance.instance_id == inst.id,
        FlowNodeInstance.node_key == node.node_key,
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
    reopened = [
        FlowNodeInstance(
            instance_id=inst.id, node_key=row.node_key, node_type=row.node_type, name=row.name,
            assignee_id=row.assignee_id, need_all_or=row.need_all_or, min_approvals=row.min_approvals,
            status="pending", dedup_key=f"{inst.id}:{row.node_key}:{row.assignee_id}:re:{inst.action_count}",
        ) for row in original
    ]
    db.add_all(reopened)
    await db.flush()
    return reopened


def save_routes(inst, routes):
    inst.canvas_progress = {**inst.canvas_progress, "review_routes": routes}


async def return_to_previous(db, inst, group, definition, actor_id):
    """第一次人工审批或明确退发起人时交还员工，其余直接退给上一步。"""
    node = group[0]
    step = next(step for step in definition["nodes"] if step.get("id", step.get("key")) == node.node_key)
    previous = []
    if step.get("reject_strategy", inst.reject_strategy) == "to_previous":
        previous = await canvas.previous_approval_groups(db, inst, node, definition)
    if not previous:
        for task in await db.scalars(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == inst.id, FlowNodeInstance.status == "pending",
        )):
            task.status = "cancelled"
        record_route(db, inst, node, actor_id, "return_applicant", "已退回发起人，可修改后重新提交。")
        return False

    for task in group:
        if task.status == "pending":
            task.status = "cancelled"
    canvas.hold_canvas_group(inst, group)
    routes = list(inst.canvas_progress.get("review_routes", []))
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
    if reopened:
        canvas.reopen_canvas_groups(inst, reopened)
    routes.append({"step": node.node_key, "original_task": node.id, "waiting": previous_keys})
    save_routes(inst, routes)
    names = "、".join(prior[0].name for prior in previous)
    record_route(db, inst, node, actor_id, "return_previous", f"已退回「{names}」重新审批。")
    return True


async def resume_returned_steps(db, inst, group, actor_id):
    """全部上一步复核通过后，才让退回的步骤重新投票。"""
    key = group[0].node_key
    routes = inst.canvas_progress.get("review_routes", [])
    if not any(key in route["waiting"] for route in routes):
        return False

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
    if reopen:
        canvas.reopen_canvas_groups(inst, reopen)
    save_routes(inst, still_waiting)
    return True
