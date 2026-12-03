"""审批运行时路由服务（对标明道云工作流能力集，W16）。

此前引擎的问题（用户反馈③）：
- approver_rule 6 种规则但运行时只认 specified_user——配「直属上级审批」
  实际落到了发起人自己头上；
- cc_or（抄送）节点被当审批节点产生待办，语义错误；
- 通知/条件穿透逻辑散落在 employee.py 两处大段重复代码里，无法维护；
- 多人审批只取 user_ids[0]，会签/或签/按比例形同虚设；
- 无审批人为空处理、无自动通过（发起人同人/已审批过）、无并行分支。

本模块统一「从某节点向后推进」的全部路由语义：

节点类型
    approval  审批（approve/reject）
    fill      填写（submit 即过，不产生通过/否决）
    cc_or     抄送（写 flow_cc 记录，不阻塞流程）
    notify    通知（穿透）
    condition 条件分支（唯一分支 cases/else；并行分支 parallel=true）
    end       结束

审批人规则（approver_rule.type）
    specified_user      指定人 user_ids
    direct_manager      发起人员工的直属上级（employee.manager_id）
    department_manager  发起人所在部门负责人（department.leader_employee_id）
    position            指定职位的全部在职员工
    role                指定角色的全部用户
    expression          暂不支持（按 empty_action 处理）

自动通过（definition.config，默认全开）
    auto_pass_same_person   发起人 = 审批人 → 自动通过
    auto_pass_approved      该审批人在本实例已通过过某节点 → 自动通过

审批人为空（节点级 empty_action）
    terminate   流程结束（保守默认）
    auto_skip   跳过该节点继续

会签组判定 group_decision（纯函数）
    any    或签：任一通过即过；全拒才拒（任一拒绝即整体拒绝——一票否决）
    all    会签：全部通过才算通过；任一拒绝即拒绝
    count  按比例/计数：通过人数 ≥ min_approvals 即过
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval import FlowActionLog, FlowCC, FlowNodeInstance
from app.models.system import Department, Employee, Role, User, UserRole
from app.services.approval_due_reminders import due_reminder_schedule
from app.services.department_leader import available_leader_accounts
from app.services.expr import evaluate_condition

APPROVAL = "approval"
FILL = "fill"
CC = "cc_or"
NOTIFY = "notify"
CONDITION = "condition"
END = "end"
START_TODO = "start"  # 退回发起人后的「重新提交」待办 node_type

APPROVABLE = frozenset({APPROVAL, FILL})
PASS_THROUGH = frozenset({NOTIFY})

MAX_STEPS = 64  # 路由循环保护


class RoutingError(Exception):
    """路由配置无法解析（fail-closed，不静默）。"""


# ---------------------------------------------------------------- 数据支撑


async def employee_user_id(db: AsyncSession, employee_id: int | None) -> int | None:
    """员工 → 登录账号 user_id（取第一个 active）。"""
    if employee_id is None:
        return None
    row = (await db.execute(
        select(User.id).where(
            User.employee_id == employee_id, User.status == "active"
        ).order_by(User.id).limit(1)
    )).scalar_one_or_none()
    return row


async def _position_user_ids(db: AsyncSession, position_id: int) -> list[int]:
    rows = (await db.execute(
        select(User.id).join(Employee, Employee.id == User.employee_id).where(
            Employee.position_id == position_id, User.status == "active"
        )
    )).scalars().all()
    return list(rows)


async def _role_user_ids(db: AsyncSession, role_code: str) -> list[int]:
    """按角色解析用户。兼容 code 与数字 id 字符串（前端历史存过 String(r.id)）。"""
    conds = [Role.code == role_code]
    if role_code.isdigit():
        conds.append(Role.id == int(role_code))
    rows = (await db.execute(
        select(UserRole.user_id)
        .join(Role, Role.id == UserRole.role_id)
        .join(User, User.id == UserRole.user_id)
        .where(or_(*conds), Role.status == "active", User.status == "active")
    )).scalars().all()
    return list(rows)


async def resolve_assignees(
    db: AsyncSession,
    rule: dict | None,
    applicant_employee_id: int | None,
    *,
    department_id: int | None = None,
) -> list[int]:
    """解析审批人规则 → 去重后的 user_id 列表（可能为空 = 审批人为空）。"""
    if not isinstance(rule, dict):
        return []
    rtype = rule.get("type")
    if rtype == "specified_user":
        return [int(u) for u in (rule.get("user_ids") or [])]
    if rtype == "direct_manager":
        emp = await db.get(Employee, applicant_employee_id) if applicant_employee_id else None
        if emp is None or emp.manager_id is None:
            return []
        uid = await employee_user_id(db, emp.manager_id)
        return [uid] if uid else []
    if rtype == "department_manager":
        if applicant_employee_id is None and department_id is None:
            return []
        applicant_department = department_id if department_id is not None else select(Employee.department_id).where(
            Employee.id == applicant_employee_id
        ).scalar_subquery()
        leader = select(Department.leader_employee_id).where(
            Department.id == applicant_department, Department.status == "active"
        ).scalar_subquery()
        account = (await db.execute(available_leader_accounts().where(Employee.id == leader))).one_or_none()
        return [account.account_id] if account is not None else []
    if rtype == "position":
        pid = rule.get("position_id")
        return await _position_user_ids(db, int(pid)) if pid else []
    if rtype == "role":
        code = rule.get("role")
        return await _role_user_ids(db, str(code)) if code else []
    return []  # expression 等：按空处理


async def resolve_step_assignees(db, inst, rule, applicant_employee_id):
    if inst.business_type != 'schedule_change' or not isinstance(rule, dict) or rule.get('type') != 'department_manager':
        return await resolve_assignees(db, rule, applicant_employee_id)
    borrowing = (inst.form_snapshot or {}).get('_secondment_schedule')
    if not isinstance(borrowing, dict):
        return await resolve_assignees(db, rule, applicant_employee_id)
    from app.models.secondment import EmployeeSecondment
    loan_id = borrowing.get('secondment_id')
    loan = await db.get(EmployeeSecondment, loan_id) if type(loan_id) is int else None
    if loan is None or loan.cancelled_at is not None or loan.host_department_id != borrowing.get('host_department_id'):
        return []
    return await resolve_assignees(db, rule, applicant_employee_id, department_id=loan.host_department_id)


# ---------------------------------------------------------------- 会签组判定


def group_decision(
    decisions: list[str], mode: str, min_approvals: int, *, canvas: bool = False
) -> str | None:
    """一组同节点待办的组状态：'approved' / 'rejected' / None(仍等待)。

    decisions 为组内每条待办的当前状态（pending/approved/rejected/skipped）。
    或签一人同意即可，会签全部同意才可通过。
    新流程按人数审批时，剩余人全部同意也不足人数即不通过。
    """
    approved = sum(1 for d in decisions if d == "approved")
    rejected = sum(1 for d in decisions if d == "rejected")
    waiting = sum(1 for d in decisions if d == "pending")

    if mode == "any":
        if approved >= 1:
            return "approved"
        if waiting == 0:
            return "rejected"
        return None
    if mode == "all":
        if rejected >= 1:
            return "rejected"
        if waiting == 0:
            return "approved"
        return None
    if mode == "count":
        if min_approvals < 1:
            min_approvals = 1
        if approved >= min_approvals:
            return "approved"
        if waiting == 0 or (canvas and approved + waiting < min_approvals):
            return "rejected"
        return None
    # 未知模式按或签兜底
    return group_decision(decisions, "any", min_approvals)


# ---------------------------------------------------------------- 条件目标


def resolve_condition_targets(
    node: dict, variables: dict
) -> tuple[list[list[str]], bool]:
    """条件节点 → (每个满足分支的 targets 列表, 是否并行)。

    唯一分支：第一个满足 case 的 targets（旧 true/false 走 _resolve_condition_targets）。
    并行分支：所有满足 case 的 targets 各成一路。
    """
    branches = node.get("branches") or {}
    parallel = bool(branches.get("parallel"))
    cases = branches.get("cases")
    if isinstance(cases, list) and cases:
        groups: list[list[str]] = []
        for case in cases:
            if not isinstance(case, dict):
                continue
            expr = case.get("expr")
            if not expr:
                continue
            try:
                hit = bool(evaluate_condition(expr, variables))
            except Exception:
                hit = False  # fail-closed：求值失败 = 不命中
            if hit:
                ts = [t for t in (case.get("targets") or []) if isinstance(t, str)]
                if ts:
                    groups.append(ts)
                    if not parallel:
                        return [ts], False
        if groups:
            return groups, parallel
        else_t = [t for t in (branches.get("else") or []) if isinstance(t, str)]
        return ([else_t] if else_t else []), False
    # 旧二元结构
    side, targets = _legacy_targets(node, variables)
    return ([targets] if targets else []), False


def _legacy_targets(node: dict, variables: dict) -> tuple[str, list[str]]:
    from app.services.approval_routing import _resolve_condition_targets as _rct

    return _rct(node, [], variables)


# ---------------------------------------------------------------- 推进引擎


@dataclass
class AdvanceResult:
    """一次推进的结果摘要。"""

    produced_todo: bool = False       # 是否产生了待审批/填写待办
    finished: bool = False            # 流程是否走到终点
    finished_status: str | None = None  # approved / terminated
    empty_action_used: str | None = None
    logs: list[dict] = field(default_factory=list)


async def _approved_actor_ids(db: AsyncSession, instance_id: int) -> set[int]:
    rows = (await db.execute(
        select(FlowActionLog.actor_id).where(
            FlowActionLog.instance_id == instance_id,
            FlowActionLog.action == "approve",
        )
    )).scalars().all()
    return set(rows)


def _config_of(nodes_def: dict) -> dict:
    cfg = nodes_def.get("config") if isinstance(nodes_def, dict) else None
    return cfg if isinstance(cfg, dict) else {}


async def advance(
    db: AsyncSession,
    inst,                       # FlowInstance
    nodes: list[dict],
    start_key: str | None,
    variables: dict,
    *,
    action_count: int,
) -> AdvanceResult:
    from app.services.approval_canvas_runtime import advance_canvas, is_canvas_definition
    if is_canvas_definition(variables.get("_definition")):
        return await advance_canvas(db, inst, nodes, start_key, variables, action_count=action_count)
    return await _advance_linear(db, inst, nodes, start_key, variables, action_count=action_count)


def queue_department_review(db, inst, node, action_count, result):
    """没有部门负责人时，保留这一步，让有办理权限的管理员接手。"""
    key = node.get("id") or node.get("key")
    db.add(FlowNodeInstance(
        instance_id=inst.id, node_key=key, node_type=node["type"], name=node.get("name") or "部门审批",
        assignee_id=None, need_all_or="any", min_approvals=1,
        dedup_key=f"{inst.id}:{key}:admin:{action_count}",
        **due_reminder_schedule(node['type'], node.get('due_reminder'), None),
    ))
    inst.current_node_key = key
    result.produced_todo = True
    result.logs.append({"action": "await_admin", "node_key": key,
                        "comment": "此步骤未找到可办理的部门负责人，等待管理员处理。"})


async def _advance_linear(
    db: AsyncSession,
    inst,                       # FlowInstance
    nodes: list[dict],
    start_key: str | None,
    variables: dict,
    *,
    action_count: int,
) -> AdvanceResult:
    """从 start_key 之后推进流程（start_key=None = 从模板头开始）。

    顺序扫描直到：产生待办（return produced_todo）或流程结束。
    - approval/fill：解析审批人 → 自动通过判定 → 生成待办 / 跳过 / 终止
    - cc_or：写 flow_cc，继续
    - notify：穿透
    - condition：唯一/并行分支，对每个命中分支继续扫描
    """
    result = AdvanceResult()
    cfg = _config_of(variables.get("_definition") or {})
    auto_same = bool(cfg.get("auto_pass_same_person", True))
    auto_approved = bool(cfg.get("auto_pass_approved", True))
    approved_actors = await _approved_actor_ids(db, inst.id) if auto_approved else set()

    idx0 = 0
    if start_key is not None:
        idx0 = next(
            (i + 1 for i, n in enumerate(nodes)
             if isinstance(n, dict) and (n.get("id") or n.get("key")) == start_key),
            0,
        )
    # 分支目标可能指向列表中后面的节点；直接线性扫即可（分支穿透在 condition 处理）

    steps = 0
    i = idx0
    while steps < MAX_STEPS:
        steps += 1
        if i >= len(nodes):
            result.finished = True
            result.finished_status = "approved"
            return result
        node = nodes[i]
        if not isinstance(node, dict):
            i += 1
            continue
        ntype = node.get("type")
        nkey = node.get("id") or node.get("key")
        if ntype == END:
            result.finished = True
            result.finished_status = "approved"
            return result
        if ntype == CONDITION:
            groups, parallel = resolve_condition_targets(node, variables)
            if not groups:
                # 所有分支为空 → 流程结束（fail-closed 但不卡死）
                result.finished = True
                result.finished_status = "approved"
                return result
            if not parallel:
                # 唯一分支：跳到目标节点继续扫描
                target_key = groups[0][0]
                tgt_idx = _index_of(nodes, target_key)
                if tgt_idx is None:
                    result.finished = True
                    result.finished_status = "approved"
                    return result
                if nodes[tgt_idx].get("type") == END:
                    result.finished = True
                    result.finished_status = "approved"
                    return result
                i = tgt_idx
                continue
            # 并行分支：对每路各推进一段（产生待办为止）
            any_todo = False
            for ts in groups:
                tkey = ts[0]
                tidx = _index_of(nodes, tkey)
                if tidx is None:
                    continue
                if nodes[tidx].get("type") == END:
                    continue
                sub = await _scan_segment(
                    db, inst, nodes, tidx, variables, result, cfg,
                    auto_same, auto_approved, approved_actors, action_count,
                )
                if sub is True:
                    any_todo = True
            if any_todo:
                result.produced_todo = True
                return result
            # 所有并行支都直接走完 → 从该条件节点之后继续（汇聚）
            i += 1
            continue
        if ntype == NOTIFY and cfg.get("routing_version") == 2:
            if (node.get("approver_rule") or {}).get("type") == "specified_user":
                await _do_cc(db, inst, node, action_count, canvas=True)
            i += 1
            continue
        if ntype in PASS_THROUGH:
            i += 1
            continue
        if ntype == CC:
            await _do_cc(db, inst, node, action_count, canvas=cfg.get("routing_version") == 2)
            i += 1
            continue
        if ntype in APPROVABLE:
            rule = node.get("approver_rule") or {}
            assignees = await resolve_step_assignees(db, inst, rule, variables.get("applicant_employee_id"))
            assignees = [a for a in assignees if a]
            if not assignees and rule.get("type") == "department_manager":
                queue_department_review(db, inst, node, action_count, result)
                return result
            if not assignees:
                empty_action = node.get("empty_action") or "terminate"
                result.empty_action_used = empty_action
                result.logs.append({
                    "action": "empty_approver", "node_key": nkey,
                    "comment": f"「{node.get('name', nkey)}」审批人为空（{empty_action}）",
                })
                if empty_action == "auto_skip":
                    i += 1
                    continue
                result.finished = True
                result.finished_status = "terminated"
                return result
            todo_assignees = []
            auto_passed = []
            for a in assignees:
                if auto_same and a == inst.applicant_id:
                    auto_passed.append((a, "发起人与审批人相同，自动通过"))
                elif auto_approved and a in approved_actors:
                    auto_passed.append((a, "该审批人已在本流程审批通过过，自动通过"))
                else:
                    todo_assignees.append(a)
            # 自动通过：落一条 approved 的节点实例 + 日志（可解释）
            for a, why in auto_passed:
                db.add(FlowNodeInstance(
                    instance_id=inst.id, node_key=nkey,
                    node_type=ntype, name=node.get("name", nkey),
                    assignee_id=a, need_all_or=node.get("need_all_or", "any"),
                    min_approvals=node.get("min_approvals", 1),
                    status="approved", approved_count=1,
                    dedup_key=f"{inst.id}:{nkey}:{a}:auto:{action_count}",
                    **due_reminder_schedule(ntype, node.get('due_reminder'), None),
                ))
                result.logs.append({
                    "action": "auto_approve", "node_key": nkey,
                    "actor_id": a, "comment": why,
                })
            # 新画布在自动同意已经达到本步骤要求时直接继续，其他人保留免办记录。
            skip_remaining = False
            if todo_assignees and auto_passed and cfg.get("routing_version") == 2:
                votes = ["approved"] * len(auto_passed) + ["pending"] * len(todo_assignees)
                skip_remaining = group_decision(votes, node.get("need_all_or", "any"), node.get("min_approvals", 1)) == "approved"
            if todo_assignees:
                for a in todo_assignees:
                    db.add(FlowNodeInstance(
                        instance_id=inst.id, node_key=nkey,
                        node_type=ntype, name=node.get("name", nkey),
                        assignee_id=a,
                        need_all_or=node.get("need_all_or", "any"),
                        min_approvals=node.get("min_approvals", 1),
                        dedup_key=f"{inst.id}:{nkey}:{a}:{action_count}",
                        status="skipped" if skip_remaining else "pending",
                        **due_reminder_schedule(ntype, node.get('due_reminder'), None if skip_remaining else a),
                    ))
                if skip_remaining:
                    i += 1
                    continue
                inst.current_node_key = nkey
                result.produced_todo = True
                return result
            # 全部自动通过 → 继续推进
            approved_actors |= {a for a, _ in auto_passed}
            i += 1
            continue
        # 未知类型：按穿透处理（校验器会拦住非法类型）
        i += 1
    # 超出步数保护：视为配置环，终止流程
    result.finished = True
    result.finished_status = "terminated"
    result.logs.append({"action": "route_guard", "comment": "路由步数超限，流程终止（疑似配置环）"})
    return result


async def _scan_segment(
    db, inst, nodes, i, variables, result, cfg,
    auto_same, auto_approved, approved_actors, action_count,
) -> bool:
    """并行分支的一路：从 nodes[i] 扫描到产生待办或走到头。返回是否产生了待办。"""
    steps = 0
    while steps < MAX_STEPS:
        steps += 1
        if i >= len(nodes):
            return False
        node = nodes[i]
        if not isinstance(node, dict):
            i += 1
            continue
        ntype = node.get("type")
        nkey = node.get("id") or node.get("key")
        if ntype == END:
            return False
        if ntype == CONDITION:
            groups, parallel = resolve_condition_targets(node, variables)
            hit = False
            for ts in groups:
                tidx = _index_of(nodes, ts[0])
                if tidx is None or nodes[tidx].get("type") == END:
                    continue
                if await _scan_segment(db, inst, nodes, tidx, variables, result, cfg,
                                       auto_same, auto_approved, approved_actors,
                                       action_count):
                    hit = True
            return hit
        if ntype in PASS_THROUGH:
            i += 1
            continue
        if ntype == CC:
            await _do_cc(db, inst, node, action_count)
            i += 1
            continue
        if ntype in APPROVABLE:
            rule = node.get("approver_rule") or {}
            assignees = await resolve_step_assignees(db, inst, rule, variables.get("applicant_employee_id"))
            assignees = [a for a in assignees if a]
            if not assignees and rule.get("type") == "department_manager":
                queue_department_review(db, inst, node, action_count, result)
                return True
            if not assignees:
                if (node.get("empty_action") or "terminate") == "auto_skip":
                    i += 1
                    continue
                result.finished = True
                result.finished_status = "terminated"
                result.logs.append({
                    "action": "empty_approver", "node_key": nkey,
                    "comment": f"「{node.get('name', nkey)}」审批人为空，流程终止",
                })
                return False
            todo = []
            auto = []
            for a in assignees:
                if auto_same and a == inst.applicant_id:
                    auto.append((a, "发起人与审批人相同，自动通过"))
                elif auto_approved and a in approved_actors:
                    auto.append((a, "该审批人已在本流程审批通过过，自动通过"))
                else:
                    todo.append(a)
            for a, why in auto:
                db.add(FlowNodeInstance(
                    instance_id=inst.id, node_key=nkey, node_type=ntype,
                    name=node.get("name", nkey), assignee_id=a,
                    need_all_or=node.get("need_all_or", "any"),
                    min_approvals=node.get("min_approvals", 1),
                    status="approved", approved_count=1,
                    dedup_key=f"{inst.id}:{nkey}:{a}:auto:{action_count}",
                    **due_reminder_schedule(ntype, node.get('due_reminder'), None),
                ))
                result.logs.append({"action": "auto_approve", "node_key": nkey,
                                    "actor_id": a, "comment": why})
            if todo:
                for a in todo:
                    db.add(FlowNodeInstance(
                        instance_id=inst.id, node_key=nkey, node_type=ntype,
                        name=node.get("name", nkey), assignee_id=a,
                        need_all_or=node.get("need_all_or", "any"),
                        min_approvals=node.get("min_approvals", 1),
                        dedup_key=f"{inst.id}:{nkey}:{a}:{action_count}",
                        **due_reminder_schedule(ntype, node.get('due_reminder'), a),
                    ))
                inst.current_node_key = nkey
                return True
            approved_actors |= {a for a, _ in auto}
            i += 1
            continue
        i += 1
    return False


async def _do_cc(db: AsyncSession, inst, node: dict, action_count: int, *, canvas=False) -> None:
    """抄送节点：解析抄送对象并写 flow_cc（不阻塞流程）。"""
    rule = node.get("approver_rule") or {}
    owner = (inst.form_snapshot or {}).get("applicant_employee_id") if canvas else None
    uids = await resolve_step_assignees(db, inst, rule, owner)
    if not canvas:
        uids = uids or [int(u) for u in (node.get("cc_user_ids") or [])]
    if canvas and uids:
        uids = list(await db.scalars(select(User.id).where(User.id.in_(uids), User.status == "active")))
    recipients = sorted(uid for uid in set(uids) if uid and (canvas or uid != inst.applicant_id))
    if not recipients:
        return
    form = None
    if node.get("type") == CC and isinstance(inst.form_snapshot, dict):
        # 只保留原申请，证明文件和下载信息不能借抄送开放。
        form = {k: v for k, v in inst.form_snapshot.items() if k != "proof_id"}
    sent_at = datetime.now(timezone.utc)
    rows = [dict(instance_id=inst.id, receiver_id=uid, node_key=node.get("id") or node.get("key"),
                 created_at=sent_at, dispatch_round=action_count, content_snapshot=form)
            for uid in recipients]
    await db.execute(insert(FlowCC).values(rows).on_conflict_do_nothing(constraint="uq_flow_cc_delivery"))


def _index_of(nodes: list[dict], key: str) -> int | None:
    for i, n in enumerate(nodes):
        if isinstance(n, dict) and (n.get("id") or n.get("key")) == key:
            return i
    return None
