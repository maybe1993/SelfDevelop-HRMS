"""有单独权限的管理员处理审批节点。审批模板维护使用原入口。"""
from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, NotFound
from app.api.employee import _commit_request_write, process_approval_vote
from app.api.flow import _instance_scope
from app.models.approval import FlowActionLog, FlowInstance, FlowNodeInstance, FlowTemplateVersion
from app.models.system import User
from app.services import approval_handling as handling
from app.services.approval_field_updates import attach_notes, current_notes
from app.services.approval_step_fields import apply_step_input, frozen_step, project_step_row
from app.services.approval_template import BUSINESS_TYPE_LABELS
from app.services.approval_visibility import approval_row_view, require_approval_contents
from app.services.employee_access import employee_access
from app.services.leave_proofs import step_proof_fields, step_proofs

router = APIRouter(prefix="/api/v1/flow/handling", tags=["flow"])


async def scoped_instance(db, principal, iid, *, lock=False):
    handling.require_manager(principal)
    access = await employee_access(db, principal)
    stmt = select(FlowInstance).where(FlowInstance.id == iid, _instance_scope(access))
    if lock:
        stmt = stmt.with_for_update()
    inst = await db.scalar(stmt.execution_options(populate_existing=True))
    if inst is None:
        raise NotFound("申请不存在或无权处理。")
    return inst


async def project_rows(db, principal, instances):
    if not instances:
        return []
    pending = list(await db.scalars(select(FlowNodeInstance)
        .where(FlowNodeInstance.instance_id.in_([i.id for i in instances]), FlowNodeInstance.status == "pending")
        .order_by(FlowNodeInstance.id)))
    users = dict((await db.execute(select(User.id, func.coalesce(func.nullif(User.display_name, ""), User.username))
        .where(User.id.in_({n.assignee_id for n in pending if n.assignee_id is not None})))).all())
    votes = await handling.voted_groups(db, principal.user_id, [inst.id for inst in instances])
    notes = await current_notes(db, [inst.id for inst in instances])
    proofs = await step_proofs(db, principal, instances)
    versions = {inst.template_version_id for inst in instances}
    definitions = dict((await db.execute(select(FlowTemplateVersion.id, FlowTemplateVersion.definition)
        .where(FlowTemplateVersion.id.in_(versions)))).all())
    result = []
    for inst in instances:
        definition = definitions.get(inst.template_version_id) or {}
        readable = handling.can_read(principal, inst)
        allowed = list(handling.ACTIONS) if inst.status == "pending" and readable else []
        if "approve" in allowed and handling.self_restricted(inst, principal.user_id, principal.employee_id):
            allowed.remove("approve")
        view = approval_row_view({"id": inst.id, "business_type": inst.business_type,
            "business_type_label": BUSINESS_TYPE_LABELS.get(inst.business_type, inst.business_type),
            "title": None, "applicant_name": None, "form": inst.form_snapshot, "status": inst.status,
            "submitted_at": inst.created_at.isoformat() if inst.created_at else None}, principal)
        pending_nodes = []
        for n in pending:
            if n.instance_id != inst.id:
                continue
            actions = allowed.copy()
            if "approve" in actions and handling.group_key(n) in votes:
                actions.remove("approve")
            step = frozen_step(definition, n.node_key)
            step_view = attach_notes(project_step_row(view, step, principal), notes.get(inst.id, []), principal, step)
            pending_nodes.append({**step_proof_fields(step_view, principal, inst.id, proofs),
                "node_type": n.node_type, "reject_strategy": step.get("reject_strategy", inst.reject_strategy),
                "step_notes": step_view.get("step_notes", []), "form": step_view["form"], "field_access": step_view.get("field_access"), "id": n.id, "node_key": n.node_key, "name": n.name,
                "assignee_id": n.assignee_id, "assignee_name": users.get(n.assignee_id, "等待管理员处理"),
                "allowed_actions": actions})
        # 有步骤字段设置时，查看者按所选待办分别核对，列表只显示单据基本信息。
        if (not definition.get("nodes") or any(item["field_access"] is not None for item in pending_nodes)
                or any("field_access" in n for n in definition["nodes"] if isinstance(n, dict))):
            view["form"] = {}
            view["title"] = view["business_type_label"]
            view["step_fields_configured"] = True
        view.update(can_act=any(item["allowed_actions"] for item in pending_nodes), pending_nodes=pending_nodes)
        result.append(view)
    from app.services.leave_labels import attach_approval_leave_labels
    await attach_approval_leave_labels(db, result)
    return result


@router.get("")
async def list_handling(db: DbSession, principal: CurrentPrincipal,
        status: str | None = Query(default=None, pattern="^(pending|approved|rejected|withdrawn|terminated)$"),
        unassigned_only: bool = False, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    handling.require_manager(principal)
    access = await employee_access(db, principal)
    predicate = _instance_scope(access)
    if unassigned_only:
        waiting = select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id == FlowInstance.id,
            FlowNodeInstance.assignee_id.is_(None), FlowNodeInstance.status == "pending").exists()
        predicate = predicate & (FlowInstance.status == "pending") & waiting
    if status:
        predicate = predicate & (FlowInstance.status == status)
    total = await db.scalar(select(func.count(FlowInstance.id)).where(predicate))
    rows = list(await db.scalars(select(FlowInstance).where(predicate).order_by(FlowInstance.id.desc())
        .offset((page - 1) * page_size).limit(page_size)))
    return {"total": total, "items": await project_rows(db, principal, rows)}


@router.get("/{instance_id}")
async def handling_detail(instance_id: int, db: DbSession, principal: CurrentPrincipal):
    inst = await scoped_instance(db, principal, instance_id)
    view, = await project_rows(db, principal, [inst])
    # 原因可能直接写有工资或证明内容，只有可以完整查看原单时才展示。
    view["timeline"] = []
    if not handling.can_read(principal, inst):
        return view
    events = list(await db.scalars(select(FlowActionLog).where(FlowActionLog.instance_id == inst.id)
                                   .order_by(FlowActionLog.id)))
    user_ids = {e.actor_id for e in events} | {(e.form_snapshot or {}).get("target") for e in events}
    names = dict((await db.execute(select(User.id, func.coalesce(func.nullif(User.display_name, ""), User.username))
        .where(User.id.in_(user_ids - {None})))).all())
    task_names = dict((await db.execute(select(FlowNodeInstance.id, FlowNodeInstance.name)
                                        .where(FlowNodeInstance.instance_id == inst.id))).all())
    for event in events:
        meta = event.form_snapshot or {}
        action = meta.get("admin_action")
        view["timeline"].append({"action": "admin_" + action if action else event.action,
            "actor_name": names.get(event.actor_id), "node_name": task_names.get(event.node_instance_id),
            "target_name": names.get(meta.get("target")), "comment": None if view.get("step_fields_configured") else event.comment,
            "at": event.created_at.isoformat()})
    return view


@router.get("/{instance_id}/assignees")
async def assignee_options(instance_id: int, db: DbSession, principal: CurrentPrincipal):
    inst = await scoped_instance(db, principal, instance_id)
    if inst.status != "pending" or not handling.can_read(principal, inst):
        raise NotFound("这份申请当前不能指定审批人。")
    return {"items": await handling.eligible_assignees(db, principal, inst)}


class AdminDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')

    field_updates: dict = Field(default_factory=dict)
    action: Literal["approve", "reject", "return", "transfer", "add_before", "add_after"]
    reason: str = Field(min_length=1, max_length=500)
    target_user_id: int | None = Field(default=None, gt=0, strict=True)

    @field_validator("reason")
    @classmethod
    def actual_reason(cls, value):
        if not value.strip():
            raise ValueError("请填写实际办理原因。")
        return value.strip()

    @model_validator(mode="after")
    def check_target(self):
        if (self.action in ("transfer", "add_before", "add_after")) != (self.target_user_id is not None):
            raise ValueError("转交或加签时请选择一位审批人。")
        return self


@router.post("/{instance_id}/tasks/{node_id}/act")
async def act_on_behalf(instance_id: int, node_id: int, payload: AdminDecision,
                         request: Request, db: DbSession, principal: CurrentPrincipal):
    handling.require_manager(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    inst = await scoped_instance(db, principal, instance_id, lock=True)
    node = await db.scalar(select(FlowNodeInstance).where(FlowNodeInstance.instance_id == inst.id,
        FlowNodeInstance.id == node_id, FlowNodeInstance.status == "pending"))
    if not node or inst.status != "pending" or inst.business_type == "si_change":
        raise NotFound("这项待办已结束或不能办理，请刷新查看。")
    require_approval_contents(principal, inst.business_type, inst.form_snapshot, instance_id=inst.id)
    if payload.action == "approve" and handling.self_restricted(inst, principal.user_id, principal.employee_id):
        raise NotFound("这份申请须由其他审批人批准。")
    await apply_step_input(db, inst, node, principal, payload.action, payload.field_updates)
    if payload.target_user_id is not None:
        if not await handling.eligible_assignees(db, principal, inst, selected=payload.target_user_id):
            raise NotFound("所选人员不能处理这份申请，请重新选择。")
        await handling.arrange(db, inst, node, principal.user_id, payload.action, payload.reason, payload.target_user_id)
        result = {"instance_id": inst.id, "status": inst.status,
                  "message": "已转交审批。" if payload.action == "transfer" else "已安排加签。"}
    else:
        vote = "approve" if payload.action == "approve" else "reject"
        result = await process_approval_vote(db, inst, node, principal.user_id, vote, payload.reason,
                                             admin_action=payload.action)
    await db.flush()
    # 业务写入和等待完成后，再核对申请人是否仍在管理员范围内及下一位办理人的资格。
    await scoped_instance(db, principal, instance_id)
    if payload.target_user_id is not None:
        # 如账号或角色此时正在修改，整笔办理稍后再试。
        from sqlalchemy.exc import DBAPIError
        try:
            await db.execute(select(User.id).where(User.id == payload.target_user_id).with_for_update(nowait=True))
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "55P03":
                raise
            await db.rollback()
            raise ApiError("ACCOUNT_BUSY", "审批人账号正在调整，请稍后重试。", status=409) from None
        if not await handling.eligible_assignees(db, principal, inst, selected=payload.target_user_id):
            raise NotFound("所选人员的办理权限已变化，请重新选择。")
    await _commit_request_write(request, db, principal)
    return result
