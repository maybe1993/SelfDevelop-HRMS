"""管理员按当前的申请范围办理待办；每次换人或加签都留下独立记录。"""
from copy import deepcopy
from datetime import datetime, timezone

from sqlalchemy import select

from app.api.deps import Forbidden, NotFound
from app.models.approval import FlowActionLog, FlowNodeInstance
from app.models.system import Permission, Role, RolePermission, User, UserRole
from app.services.approval_due_reminders import due_reminder_schedule
from app.services.approval_visibility import require_approval_contents
from app.services.employee_access import employee_access
from app.services.field_visibility import policies_for_roles, policy_pairs
from app.services.permissions import Principal

MANAGE = "flow:manage_actions"
RETIRED = ("transferred", "sign_completed", "sign_arranged")
ACTIONS = ("approve", "reject", "return", "transfer", "add_before", "add_after")


def require_manager(principal):
    if not principal.has_permission(MANAGE):
        raise Forbidden(MANAGE)


def self_restricted(inst, uid, employee_id):
    detail = inst.form_snapshot or {}
    protected = inst.business_type == "salary_adjust" or (
        inst.business_type == "makeup" and isinstance(detail.get("_makeup_target"), dict)
    ) or (
        inst.business_type == 'schedule_change' and isinstance(detail.get('_secondment_schedule'), dict)
        and detail['_secondment_schedule'].get('own_request') is True
    )
    return protected and (uid == inst.applicant_id or
                          employee_id is not None and employee_id == detail.get("applicant_employee_id"))


def can_read(principal, inst):
    if inst.business_type == "si_change":
        return False
    try:
        require_approval_contents(principal, inst.business_type, inst.form_snapshot, instance_id=inst.id)
    except (Forbidden, NotFound):
        return False
    return True


async def eligible_assignees(db, principal, inst, selected=None):
    """按管理员的人员范围、对方当前启用的角色及实际可读内容筛选。"""
    from app.services.employment_cutoffs import login_account_expired
    access = await employee_access(db, principal)
    users = select(User).where(User.status == "active")
    if not access.unrestricted:
        users = users.where(User.employee_id.in_(access.employee_ids()))
    if selected is not None:
        users = users.where(User.id == selected)
    candidates = list(await db.scalars(users.order_by(User.id)))
    ids = [user.id for user in candidates]
    memberships = {}
    rows = await db.execute(select(UserRole.user_id, Role).join(Role, Role.id == UserRole.role_id)
                            .where(UserRole.user_id.in_(ids), Role.status == "active"))
    for uid, role in rows:
        memberships.setdefault(uid, []).append(role)
    portal_roles = set(await db.scalars(select(RolePermission.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(Permission.code == "portal:access")))
    result = []
    for user in candidates:
        roles = memberships.get(user.id, [])
        is_super = any(role.is_super for role in roles)
        if not is_super and not any(role.id in portal_roles for role in roles):
            continue
        if self_restricted(inst, user.id, user.employee_id) or await login_account_expired(db, user):
            continue
        target = Principal(user.id, user.username, user.employee_id, is_super=is_super,
                           field_visibility=policy_pairs(policies_for_roles(roles)))
        if can_read(target, inst):
            result.append({"id": user.id, "name": user.display_name or user.username})
    return result


def plan_for(node):
    return deepcopy(node.handling_plan or {"people": [node.assignee_id], "index": 0})


def record(db, node, actor, action, reason, target=None):
    db.add(FlowActionLog(instance_id=node.instance_id, node_instance_id=node.id, node_key=node.node_key,
        actor_id=actor, action=action, comment=reason, form_snapshot={"target": target} if target else {},
        created_at=datetime.now(timezone.utc)))


def replace_task(db, node, plan, previous_status):
    """每换一次办理人就更换待办编号，旧页面重复提交不会代投下一票。"""
    node.status = previous_status
    next_user = plan["people"][plan["index"]]
    turn = node.dedup_key.rsplit(":", 1)[-1]
    updated = FlowNodeInstance(instance_id=node.instance_id, node_key=node.node_key, node_type=node.node_type,
        name=node.name, assignee_id=next_user, need_all_or=node.need_all_or, min_approvals=node.min_approvals,
        status="pending", handling_plan=plan, dedup_key=f"{node.instance_id}:{node.node_key}:change:{node.id}:{turn}",
        **due_reminder_schedule(node.node_type, node.due_reminder, next_user))
    db.add(updated)
    return updated


async def arrange(db, inst, node, actor, action, reason, target):
    from app.services.approval_rework import approval_group
    group = await approval_group(db, inst, node)
    if any(target in plan_for(seat)["people"] for seat in group):
        raise NotFound("所选人员已在这一步办理，请选择其他审批人。")
    plan = plan_for(node)
    index = plan["index"]
    if action == "transfer":
        plan["people"][index] = target
    else:
        plan["people"].insert(index + (action == "add_after"), target)
    record(db, node, actor, action, reason, target)
    replace_task(db, node, plan, "transferred" if action == "transfer" else "sign_arranged")


async def voted_groups(db, actor, instance_ids):
    rows = await db.execute(select(FlowNodeInstance.instance_id, FlowNodeInstance.node_key, FlowNodeInstance.dedup_key)
        .join(FlowActionLog, FlowActionLog.node_instance_id == FlowNodeInstance.id)
        .where(FlowNodeInstance.instance_id.in_(instance_ids),
               FlowActionLog.actor_id == actor, FlowActionLog.action.in_(("approve", "sign_approve", "reject"))))
    return {(iid, key, dedup.rsplit(":", 1)[-1]) for iid, key, dedup in rows}


def group_key(node):
    return node.instance_id, node.node_key, node.dedup_key.rsplit(":", 1)[-1]


async def require_distinct_vote(db, node, actor):
    if group_key(node) in await voted_groups(db, actor, [node.instance_id]):
        raise NotFound("你已在本步骤表达过意见，请由其他审批人继续办理。")


def further_signature(db, node, actor, reason):
    """同一席位上的所有人都同意后，只计入本组一票。"""
    plan = plan_for(node)
    if plan["index"] + 1 >= len(plan["people"]):
        return False
    plan["index"] += 1
    record(db, node, actor, "sign_approve", reason, plan["people"][plan["index"]])
    replace_task(db, node, plan, "sign_completed")
    return True


def required_signatures(group, decision):
    signed_seats = [n for n in group if len(plan_for(n)["people"]) > 1]
    if any(n.status == "rejected" for n in signed_seats):
        return "rejected"
    if decision == "approved" and any(n.status == "pending" for n in signed_seats):
        return None
    return decision
