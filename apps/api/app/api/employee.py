"""W8 员工端自助 API。

移动端优先的员工自助通道。所有端点**数据范围强制本人**：
- 不接受 employee_id 参数，一律从会话的 employee_id 取
- 未关联员工的账号统一 Forbidden（有可读指引）

覆盖员工端页面：
- 我的考勤（月度汇总 + 日明细）
- 我的申请（请假/加班/补卡：发起 + 我的记录 + 待我审批）
- 我的合同（到期倒计时）
- 我的培训（我的报名记录）
（我的工资条/我的社保已在 payroll.py / insurance.py 提供）
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.approval import (
    FlowActionLog,
    FlowInstance,
    FlowNodeInstance,
    FlowTemplate,
)
from app.models.attendance import DailyAttendance
from app.models.hr import Contract
from app.models.system import Employee
from app.models.training import (
    ExamPaper,
    ExamQuestion,
    TrainingCourse,
    TrainingEnrollment,
    TrainingExamAttempt,
    TrainingPlan,
)
from app.services.approval_flow import can_transition, next_status

router = APIRouter(prefix="/api/v1/my", tags=["employee-portal"])


async def _require_employee(db: DbSession, principal: CurrentPrincipal) -> Employee:
    """员工自助的统一前置：有 portal:access 权限 + 会话关联员工。

    权限先行：没有 portal:access 的账号（无论是否关联员工）
    一律拒绝——员工中心是受控入口，不是"登录就能看"。
    数据范围由 employee_id 决定，不由参数决定——这是员工端
    与管理端 API 的本质区别。
    """
    if not principal.has_permission("portal:access"):
        raise Forbidden(
            "portal:access",
            "当前账号没有员工中心访问权限（portal:access）。"
            "请联系管理员在角色管理中开通。",
        )
    if principal.employee_id is None:
        raise Forbidden(
            "portal:access",
            "当前账号未关联员工，无法使用员工自助功能。请联系 HR 在人事档案中关联。",
        )
    emp = await db.get(Employee, principal.employee_id)
    if emp is None:
        raise NotFound("员工档案不存在")
    return emp


# ---------- 我的考勤 ----------

@router.get("/attendance/summary", response_model=dict)
async def my_attendance_summary(
    db: DbSession, principal: CurrentPrincipal,
    period: str = Query(pattern=r"^\d{4}-\d{2}$"),
) -> dict:
    emp = await _require_employee(db, principal)
    year, month = int(period[:4]), int(period[5:7])
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    start = date(year, month, 1)
    end = date.fromordinal(nxt.toordinal() - 1)

    rows = (await db.execute(
        select(DailyAttendance).where(
            DailyAttendance.employee_id == emp.id,
            DailyAttendance.work_date >= start,
            DailyAttendance.work_date <= end,
        ).order_by(DailyAttendance.work_date)
    )).scalars().all()

    late_minutes = sum(r.late_minutes or 0 for r in rows)
    early_minutes = sum(r.early_leave_minutes or 0 for r in rows)
    ot_minutes = (
        sum(r.workday_ot_minutes or 0 for r in rows)
        + sum(r.restday_ot_minutes or 0 for r in rows)
        + sum(r.holiday_ot_minutes or 0 for r in rows)
    )
    absent_days = sum(1 for r in rows if r.is_absent)
    missing = sum(1 for r in rows if r.is_missing_punch)
    worked_days = sum(1 for r in rows if (r.actual_minutes or 0) > 0)

    return {
        "period": period,
        "summary": {
            "worked_days": worked_days,
            "absent_days": absent_days,
            "missing_punch_days": missing,
            "late_minutes": late_minutes,
            "early_leave_minutes": early_minutes,
            "ot_hours": round(ot_minutes / 60, 1),
        },
        "days": [{
            "work_date": r.work_date.isoformat(),
            "standard_minutes": r.standard_minutes,
            "actual_minutes": r.actual_minutes,
            "ot_minutes": (r.workday_ot_minutes or 0)
            + (r.restday_ot_minutes or 0)
            + (r.holiday_ot_minutes or 0),
            "late_minutes": r.late_minutes,
            "is_absent": r.is_absent,
            "is_missing_punch": r.is_missing_punch,
            "exceptions": r.exceptions,
        } for r in rows],
    }


# ---------- 我的申请（审批流） ----------

class LeaveRequest(BaseModel):
    # W13 反馈⑧：扩展出差/外出/调休申请类型
    # W14 反馈⑤：补卡业务类型从 punch_correction 统一为 makeup（与审批流 BUSINESS_TYPES 对齐）；
    # punch_correction 保留兼容（提交时映射到 makeup）
    request_type: str = Field(
        pattern="^(leave|overtime|punch_correction|makeup|business_trip|outing|compensatory|regular|transfer|resign|contract|salary_adjust|si_change|training)$"
    )
    title: str = Field(min_length=1, max_length=128)
    detail: dict = Field(default_factory=dict, description="业务表单内容快照")


# 员工端类型 → 审批流业务类型（W14 反馈⑤：覆盖所有表单类型）
REQUEST_TYPE_TO_BUSINESS = {
    "leave": "leave",
    "overtime": "overtime",
    "punch_correction": "makeup",
    "makeup": "makeup",
    "business_trip": "business_trip",
    "outing": "outing",
    "compensatory": "compensatory",
    "regular": "regular",
    "transfer": "transfer",
    "resign": "resign",
    "contract": "contract",
    "salary_adjust": "salary_adjust",
    "si_change": "si_change",
    "training": "training",
}


@router.post("/requests", status_code=201)
async def create_request(
    payload: LeaveRequest, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """发起申请：走审批模板（该 business_type 的已发布模板）。

    幂等键 = 类型+员工+标题+当天——同一天重复提交同一单被拦截。
    """
    emp = await _require_employee(db, principal)

    # W14 反馈⑤：员工端类型 → 审批流业务类型（punch_correction → makeup 等）
    business_type = REQUEST_TYPE_TO_BUSINESS.get(payload.request_type, payload.request_type)

    tpl = (await db.execute(
        select(FlowTemplate).where(
            FlowTemplate.business_type == business_type,
            FlowTemplate.status == "published",
        )
    )).scalar_one_or_none()
    if tpl is None or tpl.current_version_id is None:
        raise NotFound(
            f"「{business_type}」还没有可用的审批模板。请先由管理员"
            f"在流程模板中配置并发布该类型的审批流。"
        )

    today = date.today().isoformat()
    idempotency_key = (
        f"{business_type}:{emp.id}:{payload.title}:{today}"
    )
    exists = (await db.execute(
        select(FlowInstance).where(
            FlowInstance.idempotency_key == idempotency_key)
    )).scalar_one_or_none()
    if exists is not None:
        return {
            "instance_id": exists.id, "status": exists.status,
            "message": "今天已提交过同名申请（幂等），无需重复提交。",
            "idempotent": True,
        }

    form = dict(payload.detail)
    form["applicant_employee_id"] = emp.id
    form["applicant_name"] = emp.name
    form["request_type"] = business_type

    inst = FlowInstance(
        business_type=business_type,
        business_id=f"myreq-{emp.id}-{today}",
        template_version_id=tpl.current_version_id,
        applicant_id=principal.user_id,
        status="pending",
        current_node_key="start",
        form_snapshot=form,
        idempotency_key=idempotency_key,
    )
    db.add(inst)
    await db.flush()

    # 生成首节点待办：按模板定义解析第一个可执行节点（条件节点穿透）；
    # 无定义则自动结单（简化流程）
    from sqlalchemy import text as _text

    from app.services.approval_routing import find_first_approval

    ver_def = (await db.execute(
        _text("SELECT definition FROM flow_template_version WHERE id = :i"),
        {"i": tpl.current_version_id},
    )).scalar_one()
    nodes = (ver_def or {}).get("nodes") or []
    n0 = find_first_approval(nodes)
    if n0 is not None:
        # W10：新格式 approver_rule.specified_user 优先；旧格式 assignee_id 兼容
        approver_rule = n0.get("approver_rule") or {}
        assignee = None
        if approver_rule.get("type") == "specified_user" and approver_rule.get("user_ids"):
            assignee = approver_rule["user_ids"][0]
        elif n0.get("assignee_id"):
            assignee = n0["assignee_id"]
        else:
            assignee = principal.user_id
        n0_key = n0.get("key", n0.get("id", "node-1"))
        db.add(FlowNodeInstance(
            instance_id=inst.id, node_key=n0_key,
            node_type="approval", name=n0.get("name", "审批"),
            assignee_id=assignee,
            need_all_or=n0.get("need_all_or", "any"),
            min_approvals=n0.get("min_approvals", 1),
            dedup_key=f"{inst.id}:{n0_key}:{assignee}",
        ))
        inst.current_node_key = n0_key
    else:
        inst.status = "approved"
        inst.finished_at = datetime.now(timezone.utc)

    await db.commit()
    return {
        "instance_id": inst.id, "status": inst.status,
        "message": "申请已提交，等待审批。" if inst.status == "pending"
        else "申请已提交（该流程无审批节点，自动通过）。",
        "idempotent": False,
    }


@router.get("/requests", response_model=list[dict])
async def my_requests(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    emp = await _require_employee(db, principal)
    rows = (await db.execute(
        select(FlowInstance).where(
            FlowInstance.applicant_id == principal.user_id)
        .order_by(FlowInstance.id.desc()).limit(50)
    )).scalars().all()
    return [{
        "instance_id": r.id, "business_type": r.business_type,
        "title": (r.form_snapshot or {}).get("title", ""),
        "status": r.status, "submitted_at": r.created_at.isoformat()
        if r.created_at else None,
    } for r in rows]


@router.get("/requests/{instance_id}", response_model=dict)
async def my_request_detail(
    instance_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    await _require_employee(db, principal)
    inst = await db.get(FlowInstance, instance_id)
    # 只能看自己的申请（INV-041：他人的 404）
    if inst is None or inst.applicant_id != principal.user_id:
        raise NotFound("申请不存在")

    logs = (await db.execute(
        select(FlowActionLog).where(FlowActionLog.instance_id == instance_id)
        .order_by(FlowActionLog.id)
    )).scalars().all()
    nodes = (await db.execute(
        select(FlowNodeInstance).where(FlowNodeInstance.instance_id == instance_id)
        .order_by(FlowNodeInstance.id)
    )).scalars().all()
    return {
        "instance_id": inst.id, "business_type": inst.business_type,
        "status": inst.status,
        "form": inst.form_snapshot,
        "nodes": [{
            "node_key": n.node_key, "name": n.name,
            "status": n.status,
        } for n in nodes],
        "timeline": [{
            "action": lg.action, "actor_id": lg.actor_id,
            "comment": lg.comment, "at": lg.created_at.isoformat()
            if lg.created_at else None,
        } for lg in logs],
    }


# ---------- 待我审批 ----------

@router.get("/todo", response_model=list[dict])
async def my_todo(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    """待我审批的节点（员工端首页待办卡片 + HR 审批共用）。

    注意：**不要求关联员工**——管理员账号（employee_id=None）
    也可能是指定的审批人，按 user_id 匹配即可。但必须有
    portal:access 权限（审批人是被授予该权限的角色成员）。
    """
    if not principal.has_permission("portal:access"):
        raise Forbidden(
            "portal:access",
            "当前账号没有待办审批权限（portal:access）。",
        )
    rows = (await db.execute(
        select(FlowNodeInstance, FlowInstance)
        .join(FlowInstance, FlowInstance.id == FlowNodeInstance.instance_id)
        .where(
            FlowNodeInstance.assignee_id == principal.user_id,
            FlowNodeInstance.status == "pending",
            FlowInstance.status == "pending",
        )
        .order_by(FlowNodeInstance.id.desc())
    )).all()
    return [{
        "node_id": n.id, "instance_id": i.id,
        "business_type": i.business_type,
        "node_name": n.name,
        "applicant_id": i.applicant_id,
        "form": i.form_snapshot,
        "submitted_at": i.created_at.isoformat() if i.created_at else None,
    } for n, i in rows]
    rows = (await db.execute(
        select(FlowNodeInstance, FlowInstance)
        .join(FlowInstance, FlowInstance.id == FlowNodeInstance.instance_id)
        .where(
            FlowNodeInstance.assignee_id == principal.user_id,
            FlowNodeInstance.status == "pending",
            FlowInstance.status == "pending",
        )
        .order_by(FlowNodeInstance.id.desc())
    )).all()
    return [{
        "node_id": n.id, "instance_id": i.id,
        "business_type": i.business_type,
        "node_name": n.name,
        "applicant_id": i.applicant_id,
        "form": i.form_snapshot,
        "submitted_at": i.created_at.isoformat() if i.created_at else None,
    } for n, i in rows]


class ApproveAction(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=500)


@router.post("/todo/{node_id}/act", response_model=dict)
async def act_on_todo(
    node_id: int, payload: ApproveAction,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """审批动作：通过/驳回。只允许节点 assignee 本人操作。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden(
            "portal:access",
            "当前账号没有待办审批权限（portal:access）。",
        )
    node = await db.get(FlowNodeInstance, node_id)
    if node is None or node.assignee_id != principal.user_id:
        raise NotFound("待办不存在")
    inst = await db.get(FlowInstance, node.instance_id)
    if inst is None or inst.status != "pending":
        raise NotFound("该申请不在待审批状态")

    if not can_transition(inst.status, payload.action):
        raise NotFound(
            f"当前状态「{inst.status}」不能执行「{payload.action}」"
        )

    now = datetime.now(timezone.utc)
    node.status = "approved" if payload.action == "approve" else "rejected"
    if payload.action == "approve":
        node.approved_count += 1
    else:
        node.rejected_count += 1

    # 简化规则：any 节点一票即过/即驳；all 需全部通过
    node_done = (
        node.status == "rejected"
        or node.need_all_or == "any"
        or (node.need_all_or == "all" and node.approved_count >= node.min_approvals)
    )
    if node_done:
        node.status = node.status if node.status == "rejected" else "approved"
        inst.action_count += 1
        if node.status == "rejected":
            inst.status = "rejected"
            inst.finished_at = now
        else:
            # 通过：按路由引擎解析下一个节点（支持条件分支穿透）；无下一节点则实例完成
            remaining = (
                await db.execute(
                    select(func.count(FlowNodeInstance.id)).where(
                        FlowNodeInstance.instance_id == inst.id,
                        FlowNodeInstance.status == "pending",
                        FlowNodeInstance.id != node.id,
                    )
                )
            ).scalar_one()
            if remaining == 0:
                from sqlalchemy import text as _text

                from app.services.approval_routing import next_node_key

                ver_def = (await db.execute(
                    _text("SELECT definition FROM flow_template_version WHERE id = :i"),
                    {"i": inst.template_version_id},
                )).scalar_one_or_none()
                nodes = ((ver_def or {}).get("nodes")) or []
                # 条件求值变量 = 表单快照（扁平 dict；嵌套结构拍平一层）
                variables = dict(inst.form_snapshot or {})
                nxt_key, nxt = next_node_key(nodes, node.node_key, variables)

                if nxt is None or nxt_key is None:
                    inst.status = "approved"
                    inst.finished_at = now
                elif nxt.get("type") in ("approval", "cc_or", "approve"):
                    approver_rule = nxt.get("approver_rule") or {}
                    assignee = None
                    if approver_rule.get("type") == "specified_user" and approver_rule.get("user_ids"):
                        assignee = approver_rule["user_ids"][0]
                    elif nxt.get("assignee_id"):
                        assignee = nxt["assignee_id"]
                    if assignee is not None:
                        db.add(FlowNodeInstance(
                            instance_id=inst.id, node_key=nxt_key,
                            node_type="approval", name=nxt.get("name", "审批"),
                            assignee_id=assignee,
                            need_all_or=nxt.get("need_all_or", "any"),
                            min_approvals=nxt.get("min_approvals", 1),
                            dedup_key=f"{inst.id}:{nxt_key}:{assignee}:{inst.action_count}",
                        ))
                        inst.current_node_key = nxt_key
                    else:
                        # 下一节点没有可解析的审批人：流程终止为通过（fail-open 到完成，
                        # 避免申请卡死；模板校验会在发布前拦住这种情况）
                        inst.status = "approved"
                        inst.finished_at = now
                else:
                    # 解析到的目标不是审批节点（通知等）：继续向后穿透到审批或结束
                    guard = 0
                    cur_key = nxt_key
                    while guard < 32:
                        guard += 1
                        k2, n2 = next_node_key(nodes, cur_key, variables)
                        if n2 is None or k2 is None:
                            inst.status = "approved"
                            inst.finished_at = now
                            break
                        if n2.get("type") in ("approval", "cc_or", "approve"):
                            approver_rule = n2.get("approver_rule") or {}
                            assignee = None
                            if approver_rule.get("type") == "specified_user" and approver_rule.get("user_ids"):
                                assignee = approver_rule["user_ids"][0]
                            elif n2.get("assignee_id"):
                                assignee = n2["assignee_id"]
                            if assignee is None:
                                inst.status = "approved"
                                inst.finished_at = now
                                break
                            db.add(FlowNodeInstance(
                                instance_id=inst.id, node_key=k2,
                                node_type="approval", name=n2.get("name", "审批"),
                                assignee_id=assignee,
                                need_all_or=n2.get("need_all_or", "any"),
                                min_approvals=n2.get("min_approvals", 1),
                                dedup_key=f"{inst.id}:{k2}:{assignee}:{inst.action_count}",
                            ))
                            inst.current_node_key = k2
                            break
                        cur_key = k2
                    else:
                        inst.status = "approved"
                        inst.finished_at = now
            # 否则保持 pending（并行节点未审完）

    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=node.id,
        node_key=node.node_key,
        action=payload.action, actor_id=principal.user_id,
        comment=payload.comment,
        form_snapshot={"status_after": inst.status},
        created_at=now,
    ))
    await db.commit()
    return {
        "instance_id": inst.id, "status": inst.status,
        "message": f"已{'通过' if payload.action == 'approve' else '驳回'}。",
    }


# ---------- 我的合同 ----------

@router.get("/contracts", response_model=list[dict])
async def my_contracts(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    emp = await _require_employee(db, principal)
    rows = (await db.execute(
        select(Contract).where(Contract.employee_id == emp.id)
        .order_by(Contract.start_date.desc())
    )).scalars().all()
    today = date.today()
    return [{
        "contract_no": c.contract_no,
        "contract_type": c.contract_type,
        "start_date": c.start_date.isoformat(),
        "end_date": c.end_date.isoformat() if c.end_date else None,
        "days_left": (c.end_date - today).days if c.end_date else None,
        "terminated": c.terminated,
    } for c in rows]


# ---------- 我的培训 ----------

@router.get("/training", response_model=list[dict])
async def my_training(
    db: DbSession, principal: CurrentPrincipal
) -> list[dict]:
    emp = await _require_employee(db, principal)
    rows = (await db.execute(
        select(TrainingEnrollment, TrainingPlan, TrainingCourse)
        .join(TrainingPlan, TrainingPlan.id == TrainingEnrollment.plan_id)
        .join(TrainingCourse, TrainingCourse.id == TrainingPlan.course_id)
        .where(TrainingEnrollment.employee_id == emp.id)
        .order_by(TrainingPlan.training_date.desc())
    )).all()
    return [{
        "enrollment_id": e.id, "course_name": c.name,
        "plan_title": p.title, "training_date": p.training_date.isoformat(),
        "location": p.location, "status": e.status, "score": e.score,
    } for e, p, c in rows]


# ---------- W11：员工端培训（用户反馈④ 培训管理缺少员工端界面） ----------

@router.get("/training/catalog", response_model=list[dict])
async def training_catalog(
    db: DbSession, principal: CurrentPrincipal,
) -> list[dict]:
    """可报名的培训计划列表（已发布、未结束、未满员）。

    员工在此浏览所有开放报名的计划并自主报名——
    此前报名只能由 HR 在后台代操作，员工端没有入口。
    """
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    rows = (await db.execute(
        select(TrainingPlan, TrainingCourse)
        .join(TrainingCourse, TrainingCourse.id == TrainingPlan.course_id)
        .where(
            TrainingPlan.status == "published",
            TrainingPlan.training_date >= date.today(),
        )
        .order_by(TrainingPlan.training_date)
    )).all()

    plan_ids = [p.id for p, _ in rows]
    counts: dict[int, int] = {}
    mine: set[int] = set()
    if plan_ids:
        for plan_id, cnt in (
            await db.execute(
                select(TrainingEnrollment.plan_id, func.count(TrainingEnrollment.id))
                .where(TrainingEnrollment.plan_id.in_(plan_ids))
                .group_by(TrainingEnrollment.plan_id)
            )
        ).all():
            counts[plan_id] = cnt
        for plan_id, in (
            await db.execute(
                select(TrainingEnrollment.plan_id)
                .where(
                    TrainingEnrollment.plan_id.in_(plan_ids),
                    TrainingEnrollment.employee_id == emp.id,
                )
            )
        ).all():
            mine.add(plan_id)

    return [{
        "plan_id": p.id,
        "title": p.title,
        "course_name": c.name,
        "description": c.description,
        "lecturer": c.lecturer,
        "duration_hours": str(c.duration_hours),
        "training_date": p.training_date.isoformat(),
        "location": p.location,
        "capacity": p.capacity,
        "enrolled": counts.get(p.id, 0),
        "seats_left": max(0, p.capacity - counts.get(p.id, 0)),
        "enrolled_by_me": p.id in mine,
    } for p, c in rows]


@router.post("/training/catalog/{plan_id}/self-enroll", status_code=201, response_model=dict)
async def self_enroll(
    plan_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """员工自主报名（幂等：重复报名返回已报名）。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    p = await db.get(TrainingPlan, plan_id)
    if p is None or p.status != "published":
        raise NotFound("该培训计划不存在或不在报名期")
    if p.training_date < date.today():
        raise NotFound("该培训已过期，无法报名")

    exists = (await db.execute(
        select(TrainingEnrollment).where(
            TrainingEnrollment.plan_id == plan_id,
            TrainingEnrollment.employee_id == emp.id,
        )
    )).scalar_one_or_none()
    if exists is not None:
        return {"enrollment_id": exists.id, "message": "你已报名过该培训（幂等）。", "idempotent": True}

    enrolled = (
        await db.execute(
            select(func.count(TrainingEnrollment.id))
            .where(TrainingEnrollment.plan_id == plan_id)
        )
    ).scalar_one()
    if enrolled >= p.capacity:
        raise NotFound(f"名额已满（{p.capacity} 人），请联系 HR。")

    row = TrainingEnrollment(plan_id=plan_id, employee_id=emp.id, status="enrolled")
    db.add(row)
    await db.commit()
    return {
        "enrollment_id": row.id,
        "message": f"报名成功：{p.title}（{p.training_date} {p.location or ''}）。",
    }


# ---------- W13 反馈⑫⑬：员工端考试入口 ----------

async def _plan_paper(db, plan_id: int) -> ExamPaper | None:
    from app.models.training import PlanExamPaper

    row = (await db.execute(
        select(ExamPaper)
        .join(PlanExamPaper, PlanExamPaper.paper_id == ExamPaper.id)
        .where(PlanExamPaper.plan_id == plan_id)
    )).scalar_one_or_none()
    return row


@router.get("/training/catalog/{plan_id}/exam", response_model=dict)
async def get_my_exam(
    plan_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """我的考试（按计划取挂接试卷）：题目下发（不含答案）+ 我的已交记录。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    paper = await _plan_paper(db, plan_id)
    if paper is None:
        raise NotFound("该培训还没有配置考试试卷。")

    import json as _json

    ids = _json.loads(paper.question_ids)
    q_rows = (await db.execute(
        select(ExamQuestion).where(ExamQuestion.id.in_(ids))
    )).scalars().all() if ids else []
    by_id = {q.id: q for q in q_rows}
    questions = []
    for qid in ids:
        q = by_id.get(qid)
        if q is None:
            continue
        # W14 反馈⑨：判断题选项统一 正确/错误（存量题目 options 可能为空或 A/B）
        if q.question_type == "true_false":
            options = ["正确", "错误"]
        else:
            options = _json.loads(q.options) if q.options else None
        questions.append({
            "id": q.id, "question_type": q.question_type, "stem": q.stem,
            "options": options,
        })

    my_latest = (await db.execute(
        select(TrainingExamAttempt)
        .where(
            TrainingExamAttempt.plan_id == plan_id,
            TrainingExamAttempt.employee_id == emp.id,
            TrainingExamAttempt.submitted_at.isnot(None),
        )
        .order_by(TrainingExamAttempt.id.desc())
        .limit(1)
    )).scalar_one_or_none()

    # W14 反馈⑩：考试允许次数（0=不限）
    max_attempts = int(getattr(p, "max_exam_attempts", 1) or 0)
    my_count = 0
    if max_attempts > 0:
        from sqlalchemy import func as _func

        my_count = (await db.execute(
            select(_func.count(TrainingExamAttempt.id)).where(
                TrainingExamAttempt.plan_id == plan_id,
                TrainingExamAttempt.employee_id == emp.id,
                TrainingExamAttempt.submitted_at.isnot(None),
            )
        )).scalar_one()
    attempts_left = max(0, max_attempts - my_count) if max_attempts > 0 else None

    return {
        "plan_id": plan_id,
        "plan_title": p.title,
        "paper_id": paper.id,
        "paper_title": paper.title,
        "question_count": len(questions),
        "questions": questions,
        "max_exam_attempts": max_attempts,
        "attempts_used": my_count if max_attempts > 0 else None,
        "attempts_left": attempts_left,
        "last_attempt": ({
            "score": my_latest.score,
            "correct_count": my_latest.correct_count,
            "submitted_at": my_latest.submitted_at.isoformat() if my_latest.submitted_at else None,
        } if my_latest else None),
    }


class ExamSubmit(BaseModel):
    answers: dict[str, str] = Field(description='答案 {"question_id": "A"}')
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)


@router.post("/training/catalog/{plan_id}/exam/submit", response_model=dict)
async def submit_my_exam(
    plan_id: int, payload: ExamSubmit, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """交卷判分：客观题后端比对答案，成绩回填培训报名记录。"""
    if not principal.has_permission("portal:access"):
        raise Forbidden("portal:access", "员工中心访问权限（portal:access）未授予。")
    emp = await _require_employee(db, principal)

    p = await db.get(TrainingPlan, plan_id)
    if p is None:
        raise NotFound("培训计划不存在")
    paper = await _plan_paper(db, plan_id)
    if paper is None:
        raise NotFound("该培训还没有配置考试试卷。")

    # W14 反馈⑩：允许考试次数硬校验（0=不限）
    max_attempts = int(getattr(p, "max_exam_attempts", 1) or 0)
    if max_attempts > 0:
        from sqlalchemy import func as _func

        used = (await db.execute(
            select(_func.count(TrainingExamAttempt.id)).where(
                TrainingExamAttempt.plan_id == plan_id,
                TrainingExamAttempt.employee_id == emp.id,
                TrainingExamAttempt.submitted_at.isnot(None),
            )
        )).scalar_one()
        if used >= max_attempts:
            raise NotFound(
                f"考试次数已用完：该考试最多允许考 {max_attempts} 次，你已考 {used} 次。"
                "如需重考请联系 HR 调整考试次数。"
            )

    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    ids = _json.loads(paper.question_ids)
    q_rows = (await db.execute(
        select(ExamQuestion).where(ExamQuestion.id.in_(ids))
    )).scalars().all()
    answer_map = {q.id: (q.answer or "").strip() for q in q_rows}
    type_map = {q.id: q.question_type for q in q_rows}

    def _norm_answer(qid: int, ans: str) -> str:
        """提交答案规范化（W14 反馈⑨ + W15 反馈④多选归一）：

        - 判断题：对/正确/A→true，错/错误/B→false
        - 多选题：字母排序去重（"BA"/"AB" 均归一为 "AB"）
        - 单选：大写
        """
        a = str(ans).strip()
        if type_map.get(qid) == "true_false":
            au = a.upper()
            if au in {"A", "T", "TRUE", "Y", "YES", "对", "正确"}:
                return "true"
            if au in {"B", "F", "FALSE", "N", "NO", "错", "错误"}:
                return "false"
            return a
        up = a.upper()
        if type_map.get(qid) == "multi" and len(up) > 1:
            return "".join(sorted(set(up)))
        return up

    correct = 0
    answered = 0
    for qid_str, ans in payload.answers.items():
        try:
            qid = int(qid_str)
        except ValueError:
            continue
        if qid in answer_map:
            answered += 1
            if _norm_answer(qid, ans) == answer_map[qid]:
                correct += 1
    total = len(ids)
    score = round(correct / total * 100) if total else 0

    attempt = TrainingExamAttempt(
        plan_id=plan_id, paper_id=paper.id, employee_id=emp.id,
        answers=_json.dumps(payload.answers, ensure_ascii=False),
        score=score, total_questions=total, correct_count=correct,
        duration_seconds=payload.duration_seconds,
        submitted_at=_dt.now(_tz.utc),
    )
    db.add(attempt)

    # 成绩回填报名记录（若已报名）
    enr = (await db.execute(
        select(TrainingEnrollment).where(
            TrainingEnrollment.plan_id == plan_id,
            TrainingEnrollment.employee_id == emp.id,
        )
    )).scalar_one_or_none()
    if enr is not None:
        enr.score = score

    await db.commit()
    return {
        "attempt_id": attempt.id, "score": score,
        "correct_count": correct, "total_questions": total,
        "message": f"交卷成功：{correct}/{total} 题，得分 {score}。",
    }
