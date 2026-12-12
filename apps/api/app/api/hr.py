"""W3 人事管理 API。

- 岗位管理
- 花名册（受数据权限约束 + 字段权限脱敏）
- 人事生命周期：入职/转正/调动/离职（走状态白名单，非法迁移拒绝）
- 合同管理与到期预警

易用性约定：
- 花名册直接返回司龄、合同状态等派生字段，HR 不用自己算
- 合同预警按紧急程度排序，并给出「还剩 N 天」而非仅日期
- 非法操作返回可读原因（"在职状态下不能执行转正"），不是 500
"""
from __future__ import annotations

from datetime import date
import hashlib
import hmac
import json

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Integer, cast, func, or_, select, text

from app.core.employment_dates import employment_day
from app.core.login_access import current_login
from app.api.deps import (
    CurrentPrincipal,
    DbSession,
    Forbidden,
    NotFound,
)
from app.services.employment_cutoffs import shanghai_today as contract_today
from app.services.employee_access import employee_access
from app.services.field_visibility import personnel_view, require_personnel_fields
from app.models.hr import (
    Contract,
    LifecycleEvent,
    SalaryProfile,
    TransferRecord,
)
from app.models.system import Employee, Position
from app.services.hr_lifecycle import (
    CONTRACT_ACTIVE,
    EVENT_CONFIRM,
    EVENT_HIRE,
    EVENT_REHIRE,
    EVENT_RESIGN,
    EVENT_TRANSFER,
    STATUS_ACTIVE,
    STATUS_LEFT,
    STATUS_PROBATION,
    apply_event,
    InvalidTransition,
    contract_status,
    expiring_contracts,
    status_label,
    tenure,
)

router = APIRouter(prefix="/api/v1", tags=["hr"])


async def _current_employee_access(request, db, principal):
    # flush 已完成本次 SQL/FK 等待，复核失败由请求事务整体回滚。
    await current_login(request, db, lock=True)
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    return await employee_access(db, principal)


# ---------- Schemas ----------
class PositionCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    level: int = Field(default=1, ge=1, le=50)
    department_id: int | None = None


class EmployeeCreate(BaseModel):
    employee_no: str | None = Field(default=None, min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    hire_date: date
    department_id: int | None = None
    position_id: int | None = None
    manager_id: int | None = None
    phone: str | None = Field(default=None, max_length=32)
    id_card: str | None = Field(default=None, max_length=32)


class ProfileUpsert(BaseModel):
    """人事档案扩展字段（花名册详情维护）。"""

    gender: str | None = Field(default=None, max_length=8)
    birth_date: date | None = None
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=128)
    address: str | None = Field(default=None, max_length=500)
    emergency_contact: str | None = Field(default=None, max_length=64)
    emergency_phone: str | None = Field(default=None, max_length=32)
    id_card: str | None = Field(default=None, max_length=32)
    previous_employer: str | None = Field(default=None, max_length=128)
    remark: str | None = Field(default=None, max_length=500)


class LifecycleRequest(BaseModel):
    action: str = Field(description="hire/confirm/transfer/rehire/resign")
    effective_date: date
    last_pay_date: date | None = None
    department_id: int | None = None
    position_id: int | None = None
    reason: str | None = Field(default=None, max_length=500)


class ContractCreate(BaseModel):
    contract_no: str = Field(min_length=1, max_length=64)
    start_date: date
    end_date: date | None = Field(
        default=None, description="留空表示无固定期限，不会产生到期预警"
    )
    contract_type: str = Field(default="fixed_term", pattern="^(fixed_term|open_ended)$")
    # W11 合同性质 + 签订信息
    contract_category: str = Field(
        default="labor",
        pattern="^(labor|labor_renewal|intern|part_time|labor_service|"
                "confidentiality|non_compete|other)$",
    )
    signed_date: date | None = None
    probation_months: int | None = Field(default=None, ge=0, le=72)


class ContractUpdate(BaseModel):
    """合同修改：续签（新起止）、解除、基本信息修正。"""

    contract_type: str | None = Field(
        default=None, pattern="^(fixed_term|open_ended)$"
    )
    contract_category: str | None = Field(
        default=None,
        pattern="^(labor|labor_renewal|intern|part_time|labor_service|"
                "confidentiality|non_compete|other)$",
    )
    start_date: date | None = None
    end_date: date | None = None
    signed_date: date | None = None
    probation_months: int | None = Field(default=None, ge=0, le=72)
    remark: str | None = Field(default=None, max_length=500)


class ContractRenew(BaseModel):
    """续签：基于原合同生成续签合同（renewal_count+1）。

    新合同的编号默认 = 原编号 + -R{n}；起止必须晚于原合同结束。
    """

    start_date: date
    end_date: date | None = Field(
        default=None, description="留空表示续签为无固定期限"
    )
    signed_date: date | None = None
    probation_months: int | None = Field(default=None, ge=0, le=72)
    remark: str | None = Field(default=None, max_length=500)


CONTRACT_CATEGORY_LABELS: dict[str, str] = {
    "labor": "劳动合同（初签）",
    "labor_renewal": "劳动合同（续签）",
    "intern": "实习协议",
    "part_time": "兼职协议",
    "labor_service": "劳务协议",
    "confidentiality": "保密协议",
    "non_compete": "竞业限制协议",
    "other": "其他协议",
}


class SalaryProfileUpsert(BaseModel):
    expected_configuration_token: str | None = Field(default=None, min_length=64, max_length=64)
    effective_from: date
    monthly_salary: float | None = Field(default=None, ge=0)
    annual_salary: float | None = Field(default=None, ge=0)
    annual_payout_mode: str = Field(
        default="monthly", pattern="^(monthly|bimonthly|quarterly)$"
    )
    monthly_payout_ratio: float = Field(default=1.0, ge=0, le=1)


# ---------- 岗位 ----------
@router.get("/hr/positions", response_model=list[dict])
async def list_positions(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")
    rows = (
        await db.execute(select(Position).order_by(Position.level, Position.id))
    ).scalars().all()
    return [
        {"id": p.id, "code": p.code, "name": p.name, "level": p.level,
         "department_id": p.department_id, "status": p.status}
        for p in rows
    ]


@router.post("/hr/positions", status_code=201)
async def create_position(
    payload: PositionCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")
    access = await employee_access(db, principal)
    await access.require_department(db, payload.department_id)
    exists = (
        await db.execute(select(Position).where(Position.code == payload.code))
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"岗位编码「{payload.code}」已存在")

    pos = Position(
        code=payload.code, name=payload.name, level=payload.level,
        department_id=payload.department_id, status="active",
    )
    db.add(pos)
    await db.flush()
    access = await _current_employee_access(request, db, principal)
    await access.require_department(db, payload.department_id)
    await db.commit()
    await db.refresh(pos)
    return {"id": pos.id, "code": pos.code, "name": pos.name, "level": pos.level}


# ---------- 花名册 ----------
@router.get("/hr/roster", response_model=dict)
async def roster(
    db: DbSession,
    principal: CurrentPrincipal,
    keyword: str | None = Query(default=None, max_length=64),
    department_id: int | None = Query(default=None),
    status: str | None = Query(default=None, pattern="^(probation|active|left)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
) -> dict:
    """花名册。

    直接返回司龄、合同状态、部门/岗位名、联系方式等派生字段——
    HR 不用自己算、不用跳页查，这是花名册最常被问到的信息。
    敏感字段（证件号、银行卡）不在此接口返回（INV-043）。
    """
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    return await _roster_data(db, principal, keyword, department_id, status, page, page_size)


async def _roster_data(db, principal, keyword, department_id, status, page=None, page_size=None):
    today = contract_today()
    access = await employee_access(db, principal)
    stmt = select(Employee)
    count_stmt = select(func.count(Employee.id))
    conds = [access.predicate()]

    if keyword:
        like = f"%{keyword}%"
        conds.append(or_(Employee.employee_no.ilike(like), Employee.name.ilike(like)))
    if status:
        conds.append(Employee.status == status)
    if department_id is not None:
        from app.api.deps import load_subtree_department_ids

        subtree = await load_subtree_department_ids(db, department_id)
        conds.append(Employee.department_id.in_(subtree or {department_id}))

    if conds:
        stmt = stmt.where(*conds)
        count_stmt = count_stmt.where(*conds)

    total = (await db.execute(count_stmt)).scalar_one()
    stmt = stmt.order_by(Employee.employee_no, Employee.id)
    if page is not None:
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    rows = (await db.scalars(stmt)).all()
    items = []
    for offset in range(0, len(rows), 500):
        items.extend(await _roster_items(db, rows[offset:offset + 500], today))
    return personnel_view({"total": total, "items": items}, principal)


async def _roster_items(db, rows, today):
    emp_ids = [e.id for e in rows]

    # 批量取岗位/部门/档案/合同，避免 N+1
    pos_map: dict[int, str] = {}
    dept_map: dict[int, str] = {}
    profile_map: dict[int, dict] = {}
    contract_map: dict[int, dict] = {}
    if emp_ids:
        positions = (
            await db.execute(select(Position).where(Position.id.in_(
                {e.position_id for e in rows if e.position_id}
            )))
        ).scalars().all()
        pos_map = {p.id: p.name for p in positions}

        from app.models.system import Department

        departments = (
            await db.execute(select(Department).where(Department.id.in_(
                {e.department_id for e in rows if e.department_id}
            )))
        ).scalars().all()
        dept_map = {d.id: d.name for d in departments}

        from app.models.hr import PersonnelProfile

        profiles = (
            await db.execute(
                select(PersonnelProfile).where(PersonnelProfile.employee_id.in_(emp_ids))
            )
        ).scalars().all()
        for p in profiles:
            profile_map[p.employee_id] = {
                "phone": p.phone, "email": p.email, "gender": p.gender,
                "id_card_masked": p.id_card,
                "emergency_contact": p.emergency_contact,
                "emergency_phone": p.emergency_phone,
                "entry_mode": p.previous_employer,
            }

        contracts = (
            await db.execute(
                select(Contract)
                .where(Contract.employee_id.in_(emp_ids), Contract.terminated.is_(False))
                .order_by(Contract.end_date.is_(None), Contract.end_date)
            )
        ).scalars().all()
        for c in contracts:
            if c.employee_id not in contract_map:
                contract_map[c.employee_id] = {
                    "contract_no": c.contract_no,
                    "contract_type": c.contract_type,
                    "start_date": c.start_date.isoformat(),
                    "end_date": c.end_date.isoformat() if c.end_date else None,
                    "days_left": (c.end_date - today).days if c.end_date else None,
                }

    items = []
    for e in rows:
        hire = employment_day(e.hire_date) if e.hire_date else None
        leave = employment_day(e.leave_date) if e.leave_date else None
        prof = profile_map.get(e.id, {})
        items.append(
            {
                "id": e.id,
                "employee_no": e.employee_no,
                "name": e.name,
                "department_id": e.department_id,
                "department_name": dept_map.get(e.department_id) if e.department_id else None,
                "position_id": e.position_id,
                "position_name": pos_map.get(e.position_id) if e.position_id else None,
                "status": e.status,
                "status_label": status_label(e.status),
                "hire_date": hire.isoformat() if hire else None,
                "leave_date": leave.isoformat() if leave else None,
                "last_pay_date": e.last_pay_date.isoformat() if e.last_pay_date else None,
                "tenure": tenure(hire, leave, today) if hire else None,
                "contract": contract_map.get(e.id),
                "phone": prof.get("phone"),
                "email": prof.get("email"),
                "gender": prof.get("gender"),
                "id_card_masked": prof.get("id_card_masked"),
                "emergency_contact": prof.get("emergency_contact"),
                "emergency_phone": prof.get("emergency_phone"),
            }
        )

    return items


@router.get("/hr/roster/export")
async def export_roster(
    request: Request, db: DbSession, principal: CurrentPrincipal,
    keyword: str | None = Query(default=None, max_length=64),
    department_id: int | None = Query(default=None),
    status: str | None = Query(default=None, pattern="^(probation|active|left)$"),
):
    from fastapi.responses import Response
    from starlette.concurrency import run_in_threadpool
    from app.core.logging import get_logger
    from app.services.roster_export import make_workbook

    for permission in ("employee:read", "employee:roster_export"):
        if not principal.has_permission(permission):
            raise Forbidden(permission, "请联系管理员开通花名册查看和导出权限。")
    data = await _roster_data(db, principal, keyword, department_id, status)
    content = await run_in_threadpool(make_workbook, data["items"])
    access = await _current_employee_access(request, db, principal)
    ids = [e["id"] for e in data["items"]]
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset + 500]
        visible = await db.scalars(select(Employee.id).where(
            Employee.id.in_(batch), access.predicate()).with_for_update(read=True))
        if set(visible) != set(batch):
            raise Forbidden("employee:roster_export", "员工范围已变化，请刷新花名册再导出。")
    get_logger("hrms.roster").info("导出人事花名册", extra={"user_id": principal.user_id,
        "context": {"department_id": department_id, "employee_status": status,
                    "keyword_filter_used": bool(keyword), "employee_count": len(ids),
                    "included_departments": sorted({item["department_id"] for item in data["items"]
                                                    if item["department_id"] is not None}),
                    "scope_types": sorted(principal.scope_map())}})
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=roster.xlsx",
                             "Cache-Control": "private, no-store"})


# ---------- 生命周期 ----------
async def _assign_employee_no(db, supplied):
    # 自动号和手填号共用事务锁，直到本次建档提交或回滚。
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('hrms-employee-number'))"))
    if supplied is not None:
        if await db.scalar(select(Employee.id).where(Employee.employee_no == supplied)) is not None:
            raise NotFound(f'工号「{supplied}」已存在，请更换')
        return supplied
    last = await db.scalar(select(func.max(cast(func.substr(Employee.employee_no, 2), Integer)))
                           .where(Employee.employee_no.op('~')('^E[0-9]{4}$')))
    number = (last or 0) + 1
    if number > 9999:
        from app.api.auth import ApiError
        raise ApiError('EMPLOYEE_NUMBER_EXHAUSTED', '自动工号已用到 E9999，请填写一个未使用的工号。', 409)
    return f'E{number:04d}'


@router.post("/hr/employees", status_code=201)
async def create_employee(
    payload: EmployeeCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """入职。可选带手机号/证件号，直接建人事档案。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")
    require_personnel_fields(principal, payload.model_dump(exclude_unset=True))

    access = await employee_access(db, principal)
    await access.require_department(db, payload.department_id)

    employee_no = await _assign_employee_no(db, payload.employee_no)
    emp = Employee(
        employee_no=employee_no, name=payload.name,
        department_id=payload.department_id, position_id=payload.position_id,
        manager_id=payload.manager_id, status="",
    )
    # 状态迁移统一走白名单校验，非法迁移抛 InvalidTransition
    apply_event(emp, EVENT_HIRE, effective_date=payload.hire_date)
    db.add(emp)
    await db.flush()

    if payload.phone or payload.id_card:
        from app.models.hr import PersonnelProfile

        db.add(PersonnelProfile(
            employee_id=emp.id, phone=payload.phone, id_card=payload.id_card,
        ))

    db.add(
        LifecycleEvent(
            employee_id=emp.id, action=EVENT_HIRE,
            status_before="", status_after=emp.status,
            effective_date=payload.hire_date,
            department_after=payload.department_id,
            position_after=payload.position_id,
            operated_by=principal.employee_id,
        )
    )
    await db.flush()
    access = await _current_employee_access(request, db, principal)
    await access.require_department(db, payload.department_id)
    await access.employee(db, emp.id)
    await db.commit()
    await db.refresh(emp)
    return {"id": emp.id, "employee_no": emp.employee_no, "status": emp.status}


@router.get("/hr/employees/{employee_id}")
async def employee_detail(
    employee_id: int, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """员工详情：主数据 + 档案 + 合同 + 生命周期事件（花名册详情抽屉）。"""
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")
    access = await employee_access(db, principal)
    emp = await access.employee(db, employee_id)

    from app.models.hr import LifecycleEvent as LE
    from app.models.hr import PersonnelProfile

    prof = (await db.execute(
        select(PersonnelProfile).where(PersonnelProfile.employee_id == employee_id)
    )).scalars().first()
    contracts = (await db.execute(
        select(Contract).where(Contract.employee_id == employee_id)
        .order_by(Contract.start_date.desc())
    )).scalars().all()
    events = (await db.execute(
        select(LE).where(LE.employee_id == employee_id)
        .order_by(LE.effective_date.desc())
    )).scalars().all()

    dept_name = pos_name = None
    if emp.department_id:
        from app.models.system import Department

        dept_name = (await db.execute(
            select(Department.name).where(Department.id == emp.department_id)
        )).scalar_one_or_none()
    if emp.position_id:
        pos_name = (await db.execute(
            select(Position.name).where(Position.id == emp.position_id)
        )).scalar_one_or_none()

    today = date.today()
    hire = employment_day(emp.hire_date) if emp.hire_date else None
    return personnel_view({
        "id": emp.id, "employee_no": emp.employee_no, "name": emp.name,
        "department_id": emp.department_id, "department_name": dept_name,
        "position_id": emp.position_id, "position_name": pos_name,
        "status": emp.status, "status_label": status_label(emp.status),
        "hire_date": hire.isoformat() if hire else None,
        "leave_date": employment_day(emp.leave_date).isoformat() if emp.leave_date else None,
        "last_pay_date": emp.last_pay_date.isoformat() if emp.last_pay_date else None,
        "tenure": tenure(hire, employment_day(emp.leave_date) if emp.leave_date else None, today)
        if hire else None,
        "profile": {
            "gender": prof.gender if prof else None,
            "birth_date": prof.birth_date.isoformat() if prof and prof.birth_date else None,
            "phone": prof.phone if prof else None,
            "email": prof.email if prof else None,
            "address": prof.address if prof else None,
            "emergency_contact": prof.emergency_contact if prof else None,
            "emergency_phone": prof.emergency_phone if prof else None,
            "id_card_masked": prof.id_card if prof else None,
            "previous_employer": prof.previous_employer if prof else None,
            "remark": prof.remark if prof else None,
        },
        "contracts": [{
            "id": c.id, "contract_no": c.contract_no,
            "contract_type": c.contract_type,
            "start_date": c.start_date.isoformat(),
            "end_date": c.end_date.isoformat() if c.end_date else None,
            "terminated": c.terminated,
            "days_left": (c.end_date - today).days
            if c.end_date and not c.terminated else None,
        } for c in contracts],
        "lifecycle": [{
            "action": ev.action, "status_after": ev.status_after,
            "effective_date": ev.effective_date.isoformat(),
            "last_pay_date": ev.last_pay_date.isoformat() if ev.last_pay_date else None,
            "reason": ev.reason,
        } for ev in events],
    }, principal)


@router.put("/hr/employees/{employee_id}/profile")
async def upsert_profile(
    employee_id: int, payload: ProfileUpsert, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """维护人事档案扩展字段（手机/邮箱/紧急联系人/证件号等）。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")
    access = await employee_access(db, principal)
    emp = await access.employee(db, employee_id)

    from app.models.hr import PersonnelProfile

    data = payload.model_dump(exclude_unset=True)
    require_personnel_fields(principal, data)
    prof = (await db.execute(
        select(PersonnelProfile).where(PersonnelProfile.employee_id == employee_id)
    )).scalars().first()
    if prof is None:
        prof = PersonnelProfile(employee_id=employee_id)
        db.add(prof)
    for k, v in data.items():
        setattr(prof, k, v)
    await db.flush()
    access = await _current_employee_access(request, db, principal)
    await access.employee(db, employee_id)
    await db.commit()
    return {"employee_id": employee_id, "message": f"{emp.name} 的档案已保存"}


@router.post("/hr/employees/{employee_id}/lifecycle")
async def employee_lifecycle(
    employee_id: int,
    payload: LifecycleRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    """转正/调动/离职/返聘。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")
    require_personnel_fields(principal, {'effective_date': payload.effective_date})

    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    access = await employee_access(db, principal)
    emp = await access.employee(db, employee_id)
    emp = await db.scalar(select(Employee).where(Employee.id == emp.id)
        .with_for_update().execution_options(populate_existing=True))

    if payload.department_id is not None and payload.department_id != emp.department_id:
        await access.require_department(db, payload.department_id)

    from app.services.personnel_approval_effects import shanghai_today
    from app.services.personnel_changes import record_change
    from app.api.auth import ApiError
    if payload.action in (EVENT_CONFIRM, EVENT_TRANSFER) and payload.effective_date > shanghai_today():
        raise ApiError('PERSONNEL_FUTURE_APPROVAL_REQUIRED',
                       '未来日期的转正、调动请提交带有生效日期的审批，批准后到期办理；本次未修改员工档案', status=409)
    if payload.action == 'resign':
        if payload.last_pay_date is None:
            raise ApiError('FINAL_PAY_DATE_REQUIRED', '请分别填写最后工作日期和最后计薪日期。', status=422)
        if emp.hire_date and min(payload.effective_date, payload.last_pay_date) < employment_day(emp.hire_date):
            raise ApiError('INVALID_DEPARTURE_DATE', '最后工作日期和最后计薪日期不能早于入职日期。', status=422)
        if emp.last_pay_date is not None:
            raise ApiError('DEPARTURE_ALREADY_PLANNED', '员工已有离职安排，请先核对原安排。', status=409)
    elif payload.last_pay_date is not None:
        raise ApiError('UNEXPECTED_PAY_DATE', '只有办理离职才需要填写最后计薪日期。', status=422)
    before_status = emp.status
    before_dept, before_pos = emp.department_id, emp.position_id
    try:
        scheduled = payload.action == 'resign' and payload.effective_date >= shanghai_today()
        if scheduled:
            from app.services.direct_departure import plan_departure
            await plan_departure(db, emp, payload.effective_date, payload.last_pay_date,
                                 reason=payload.reason, operator=principal.employee_id)
        else:
            await record_change(db, emp, payload.action, effective_date=payload.effective_date,
                department_id=payload.department_id, position_id=payload.position_id,
                reason=payload.reason, operated_by=principal.employee_id, last_pay_date=payload.last_pay_date)
    except InvalidTransition as exc:
        await db.rollback()
        raise NotFound(exc.message)

    access = await _current_employee_access(request, db, principal)
    await access.employee(db, employee_id)
    # 他人调动前后的部门都须仍在范围内；本人不新增原本没有的部门限制。
    if payload.action == EVENT_TRANSFER and employee_id != principal.employee_id:
        await access.require_department(db, before_dept)
    if payload.department_id is not None and payload.department_id != before_dept:
        await access.require_department(db, payload.department_id)
    if payload.action == 'resign':
        # 办理人本人补办离职时，先在锁定账号与员工的事务内核完权限，再登记使本人会话到期的日期。
        emp.last_pay_date = payload.last_pay_date
    await db.commit()
    return {
        "employee_id": emp.id,
        "status_before": before_status,
        "status_after": emp.status,
        "status_label": status_label(emp.status),
        "message": ("离职安排已登记，最后工作日当天仍在岗。" if scheduled else
                    f"{emp.name} 的状态已更新为「{status_label(emp.status)}」"),
    }


# ---------- 合同 ----------
@router.get("/hr/contracts/expiring", response_model=list[dict])
async def list_expiring_contracts(
    db: DbSession,
    principal: CurrentPrincipal,
    warn_days: int = Query(default=30, ge=1, le=180),
) -> list[dict]:
    """合同到期预警（按紧急程度排序）。

    Gate 门槛要求定时任务实测触发，这里是查询侧；
    定时任务复用同一判定函数，保证口径一致。
    """
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    today = contract_today()
    access = await employee_access(db, principal)
    rows = (
        await db.execute(
            select(Contract).where(Contract.employee_id.in_(access.employee_ids()))
            .where(Contract.terminated.is_(False), Contract.end_date.isnot(None))
            .order_by(Contract.end_date)
        )
    ).scalars().all()

    if not rows:
        return []

    # 批量取员工姓名，避免 N+1
    emp_ids = {c.employee_id for c in rows}
    emps = (
        await db.execute(select(Employee).where(Employee.id.in_(emp_ids)))
    ).scalars().all()
    name_map = {e.id: e.name for e in emps}

    candidates = [
        {
            "employee_id": c.employee_id,
            "employee_name": name_map.get(c.employee_id, ""),
            "contract_no": c.contract_no,
            "start_date": c.start_date,
            "end_date": c.end_date,
        }
        for c in rows
    ]
    return expiring_contracts(candidates, today=today, warn_days=warn_days)


@router.post("/hr/contracts", status_code=201)
async def create_contract(
    employee_id: int,
    payload: ContractCreate,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    access = await employee_access(db, principal)
    emp = await access.employee(db, employee_id)

    if payload.end_date is not None and payload.end_date < payload.start_date:
        raise NotFound("合同到期日不能早于起始日")
    if payload.signed_date is not None and payload.start_date is not None \
            and payload.signed_date > payload.start_date:
        # 签订日期晚于起始日允许（先入职后补签），但给出提示性语义——不阻断
        pass

    from app.services.contract_approval import CompletionError, ensure_number_available
    try:
        await ensure_number_available(db, payload.contract_no)
    except CompletionError as exc:
        raise NotFound(str(exc)) from None
    contract = Contract(
        employee_id=employee_id,
        contract_no=payload.contract_no,
        contract_type=payload.contract_type,
        contract_category=payload.contract_category,
        signed_date=payload.signed_date,
        probation_months=payload.probation_months,
        start_date=payload.start_date,
        end_date=payload.end_date,
        renewal_count=0, terminated=False,
    )
    db.add(contract)
    await db.flush()
    access = await _current_employee_access(request, db, principal)
    await access.employee(db, employee_id)
    await db.commit()
    await db.refresh(contract)
    return {
        "id": contract.id,
        "contract_no": contract.contract_no,
        "end_date": contract.end_date.isoformat() if contract.end_date else None,
        "message": "合同已创建" + ("（无固定期限）" if not contract.end_date else ""),
    }


# ---------- W11：人事合同管理（用户反馈①） ----------

@router.get("/hr/contracts", response_model=dict)
async def list_contracts(
    db: DbSession,
    principal: CurrentPrincipal,
    keyword: str | None = Query(default=None, max_length=64),
    category: str | None = Query(default=None, max_length=24),
    status: str | None = Query(
        default=None, description="active生效/terminated已解除/expiring即将到期/expired已到期"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """合同台账：全部合同（含已解除），支持关键字/性质/状态筛选。

    花名册只显示当前生效合同；这里是**全部**，供 HR 统一管理初签/续签/协议。
    """
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    access = await employee_access(db, principal)
    stmt = (
        select(Contract, Employee).where(access.predicate())
        .join(Employee, Employee.id == Contract.employee_id)
        .order_by(Contract.start_date.desc(), Contract.id.desc())
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(Employee.name.ilike(like), Contract.contract_no.ilike(like)))
    if category:
        stmt = stmt.where(Contract.contract_category == category)

    rows = (await db.execute(stmt)).all()
    today = contract_today()

    def _row_status(c: Contract) -> str:
        return contract_status(start_date=c.start_date, end_date=c.end_date, today=today,
                               terminated=c.terminated)

    if status:
        rows = [r for r in rows if _row_status(r[0]) == status]

    total = len(rows)
    start = (page - 1) * page_size
    page_rows = rows[start:start + page_size]

    from app.services.field_visibility import display_value, field_mode
    remark_mode = field_mode(principal, 'employee:view_other_sensitive', 'personnel')
    items = []
    for c, e in page_rows:
        items.append({
            "id": c.id,
            "employee_id": c.employee_id,
            "employee_name": e.name,
            "employee_no": e.employee_no,
            "contract_no": c.contract_no,
            "contract_type": c.contract_type,
            "contract_category": c.contract_category,
            "contract_category_label": CONTRACT_CATEGORY_LABELS.get(
                c.contract_category, c.contract_category
            ),
            "signed_date": c.signed_date.isoformat() if c.signed_date else None,
            "start_date": c.start_date.isoformat(),
            "end_date": c.end_date.isoformat() if c.end_date else None,
            "probation_months": c.probation_months,
            "renewal_count": c.renewal_count,
            "terminated": c.terminated,
            "terminated_date": c.terminated_date.isoformat() if c.terminated_date else None,
            "days_left": (c.end_date - today).days if c.end_date else None,
            "status": _row_status(c),
            "remark": display_value(c.remark, remark_mode),
        })
    return {"total": total, "items": items}



@router.get('/hr/contracts/{contract_id}/history')
async def contract_history(contract_id: int, db: DbSession, principal: CurrentPrincipal,
        page: int = Query(default=1, ge=1, le=2147483647), page_size: int = Query(default=20, ge=1, le=100)):
    from app.services.contract_history import read_history
    if not principal.has_permission('employee:read'):
        raise Forbidden('employee:read')
    access = await employee_access(db, principal)
    contract = await access.record(db, Contract, contract_id, '合同不存在或无权访问')
    return await read_history(db, contract, principal, page, page_size)


@router.put("/hr/contracts/{contract_id}", response_model=dict)
async def update_contract(
    contract_id: int, payload: ContractUpdate, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """修改合同（期限/性质/签订信息/备注）。已解除的合同不允许再改期限。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    access = await employee_access(db, principal)
    c = await access.record(db, Contract, contract_id, "合同不存在或无权访问")
    from app.services.attendance_freshness import lock_employees
    await lock_employees(db, [c.employee_id], no_key=True)
    await db.scalar(select(Contract).where(Contract.id == contract_id)
        .with_for_update().execution_options(populate_existing=True))
    # 业务等待结束后再复核账号；同时按当前人员关系重新检查这份合同。
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    c = await access.record(db, Contract, contract_id, "合同不存在或无权访问")

    from app.models.contract_effect import ContractManualChange
    from app.services.approval_completion import CompletionError
    from app.services.contract_approval import amendment_values, terms
    before = terms(c)
    try:
        changes = amendment_values(c, payload.model_dump(exclude_none=True))
    except CompletionError as exc:
        raise NotFound(str(exc)) from exc
    if {'start_date', 'end_date'} & changes.keys():
        if c.terminated:
            raise NotFound("这份合同已解除，无法更改起止日期。请核对合同编号。")
        end = changes.get('end_date', c.end_date)
        if end is not None and end < changes.get('start_date', c.start_date):
            raise NotFound("合同到期日不能早于起始日")
    for field, value in changes.items():
        setattr(c, field, value)

    after = terms(c)
    if after != before:
        db.add(ContractManualChange(contract_id=c.id, operator_id=principal.user_id,
                                    before_terms=before, after_terms=after))
    await db.commit()
    return {
        "id": c.id, "contract_no": c.contract_no,
        "message": f"合同「{c.contract_no}」已保存。",
    }


@router.post("/hr/contracts/{contract_id}/renew", status_code=201, response_model=dict)
async def renew_contract(
    contract_id: int, payload: ContractRenew, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """续签：生成一份新的续签合同（renewal_count+1），原合同保持不变。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    access = await employee_access(db, principal)
    c = await access.record(db, Contract, contract_id, "合同不存在或无权访问")
    from app.services.contract_approval import CompletionError, ensure_number_available, locked_contract
    c = await locked_contract(db, c.id, c.employee_id)
    if c is None:
        raise NotFound("合同不存在或无权访问")
    if c.terminated:
        raise NotFound("合同已解除，不能续签。请走新签。")
    if payload.start_date < c.start_date:
        raise NotFound(f"续签起始日（{payload.start_date}）不能早于原合同起始日（{c.start_date}）")
    if c.end_date is not None and payload.end_date is not None \
            and payload.end_date <= c.end_date:
        raise NotFound(
            f"续签到期日（{payload.end_date}）必须晚于原合同到期日（{c.end_date}）"
        )

    n = c.renewal_count + 1
    new_no = f"{c.contract_no}-R{n}"
    try:
        await ensure_number_available(db, new_no)
    except CompletionError as exc:
        raise NotFound(str(exc)) from None

    # 连续续签两次固定期限 → 提示无固定期限合规要求（不阻断）
    hint = ""
    if c.contract_type == "fixed_term" and payload.end_date is not None and n >= 2:
        hint = "（已连续两次固定期限续签，法律规定第三次应签无固定期限合同）"

    row = Contract(
        employee_id=c.employee_id,
        contract_no=new_no,
        contract_type="open_ended" if payload.end_date is None else "fixed_term",
        contract_category="labor_renewal",
        signed_date=payload.signed_date or contract_today(),
        probation_months=payload.probation_months,
        start_date=payload.start_date,
        end_date=payload.end_date,
        renewal_count=n,
        terminated=False,
        remark=payload.remark,
    )
    db.add(row)
    await db.flush()
    access = await _current_employee_access(request, db, principal)
    await access.record(db, Contract, contract_id, "合同不存在或无权访问")
    await access.employee(db, row.employee_id)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id, "contract_no": row.contract_no,
        "message": f"续签合同「{new_no}」已创建{hint}",
    }


@router.post("/hr/contracts/{contract_id}/terminate", response_model=dict)
async def terminate_contract(
    contract_id: int, payload: dict, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """解除合同（标记 terminated，保留历史）。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    access = await employee_access(db, principal)
    c = await access.record(db, Contract, contract_id, "合同不存在或无权访问")
    from app.services.contract_approval import locked_contract
    c = await locked_contract(db, c.id, c.employee_id)
    if c is None:
        raise NotFound("合同不存在或无权访问")
    if c.terminated:
        return {"id": c.id, "message": "该合同此前已解除，本次未重复处理。", "idempotent": True}

    c.terminated = True
    c.terminated_date = contract_today()
    remark = payload.get("remark")
    if remark:
        c.remark = remark
    await db.flush()
    access = await _current_employee_access(request, db, principal)
    await access.record(db, Contract, contract_id, "合同不存在或无权访问")
    await db.commit()
    return {
        "id": c.id, "contract_no": c.contract_no,
        "message": f"合同「{c.contract_no}」已解除（保留历史记录）。",
    }


# ---------- 薪资档案 ----------
def _salary_profile_values(profile: SalaryProfile) -> dict:
    return {
        "id": profile.id, "employee_id": profile.employee_id,
        "effective_from": profile.effective_from.isoformat(),
        "monthly_salary": str(profile.monthly_salary) if profile.monthly_salary is not None else None,
        "annual_salary": str(profile.annual_salary) if profile.annual_salary is not None else None,
        "annual_payout_mode": profile.annual_payout_mode,
        "monthly_payout_ratio": str(profile.monthly_payout_ratio),
        "currency": profile.currency, "status": profile.status,
    }


async def _last_rehire(db, employee_id):
    return await db.scalar(select(LifecycleEvent).where(
        LifecycleEvent.employee_id == employee_id, LifecycleEvent.action == 'rehire'
    ).order_by(LifecycleEvent.id.desc()).limit(1))


def _salary_configuration_token(employee_id: int, profiles: list[SalaryProfile], rehire=None) -> str:
    from app.core.config import get_settings
    payload = json.dumps({"employee_id": employee_id,
                          **({"rehire": [rehire.id, rehire.effective_date.isoformat()]} if rehire else {}),
                          "profiles": [_salary_profile_values(p) for p in sorted(profiles, key=lambda p: p.id)]},
                         sort_keys=True, separators=(",", ":")).encode()
    # 内容被隐藏时也可返回版本凭据；使用密钥，避免凭公开摘要猜测工资金额。
    return hmac.new(get_settings().SECRET_KEY.encode(), payload, hashlib.sha256).hexdigest()


@router.get("/hr/employees/{employee_id}/salary-profiles")
async def salary_profile_history(
    employee_id: int, db: DbSession, principal: CurrentPrincipal,
    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=200),
) -> dict:
    if not principal.has_permission("payroll:read"):
        raise Forbidden("payroll:read")
    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    profiles = list((await db.scalars(select(SalaryProfile).where(
        SalaryProfile.employee_id == employee_id).order_by(SalaryProfile.id))).all())
    ordered = sorted(profiles, key=lambda p: (p.effective_from, p.id), reverse=True)
    from app.services.field_visibility import payroll_management_view
    return payroll_management_view({
        "total": len(ordered), "employee_id": employee_id,
        "configuration_token": _salary_configuration_token(employee_id, profiles, await _last_rehire(db, employee_id)),
        "items": [_salary_profile_values(p) for p in ordered[(page - 1) * page_size:page * page_size]],
    }, principal)


@router.put("/hr/employees/{employee_id}/salary-profile")
async def upsert_salary_profile(
    employee_id: int,
    payload: SalaryProfileUpsert,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    """配置员工薪资档案（年薪逐人配置）。"""
    if not principal.has_permission("salary:write"):
        raise Forbidden("salary:write")
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    from app.services.field_visibility import require_visible
    require_visible(principal, 'payroll:view_amount', 'payroll')

    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    # 锁定员工这一行，让同一员工的两份旧表单先后核对，只有一份可新增。
    await db.execute(select(Employee.id).where(Employee.id == employee_id).with_for_update(key_share=True))
    # 等待期间可能已被收权；重新核对并锁住登录版本，直至本次保存提交。
    access = await _current_employee_access(request, db, principal)
    await access.employee(db, employee_id)
    profiles = list((await db.scalars(select(SalaryProfile).where(
        SalaryProfile.employee_id == employee_id).order_by(SalaryProfile.id))).all())
    rehire = await _last_rehire(db, employee_id)
    current_token = _salary_configuration_token(employee_id, profiles, rehire)
    if not payload.expected_configuration_token or not hmac.compare_digest(
        payload.expected_configuration_token, current_token
    ):
        from app.api.auth import ApiError
        raise ApiError("SALARY_CONFIGURATION_CHANGED", "薪资档案已变化或未读取完整，请重新打开核对后再保存", 409)

    if payload.monthly_salary is None and payload.annual_salary is None:
        raise NotFound("月薪与年薪至少填写一项")

    from decimal import Decimal

    profile = SalaryProfile(
        employee_id=employee_id,
        effective_from=payload.effective_from,
        monthly_salary=(
            Decimal(str(payload.monthly_salary)) if payload.monthly_salary is not None else None
        ),
        annual_salary=(
            Decimal(str(payload.annual_salary)) if payload.annual_salary is not None else None
        ),
        annual_payout_mode=payload.annual_payout_mode,
        monthly_payout_ratio=Decimal(str(payload.monthly_payout_ratio)),
        currency="CNY", status="active",
    )
    db.add(profile)
    await db.commit()
    await db.refresh(profile)
    return {
        "id": profile.id,
        "employee_id": employee_id,
        "effective_from": profile.effective_from.isoformat(),
        "configuration_token": _salary_configuration_token(employee_id, [*profiles, profile], rehire),
        "message": "薪资档案已保存（带生效日期，历史不被覆盖）",
    }


# ---------- 已批准的转正、调动安排 ----------
class PersonnelEffectCancellation(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


async def _effect_access(db, principal, row, *, write=False):
    code = 'employee:write' if write else 'employee:read'
    if not principal.has_permission(code):
        raise Forbidden(code)
    require_personnel_fields(principal, {'effective_date': row.effective_date})
    access = await employee_access(db, principal)
    await access.employee(db, row.employee_id)
    if write and row.business_type == 'transfer':
        await access.require_department(db, row.target_department_id)
    return access


async def _effect_view(db, principal, access, row):
    from app.models.system import Department
    from app.services.personnel_approval_effects import shanghai_today, view
    from app.services.field_visibility import display_value, field_mode
    emp = await db.get(Employee, row.employee_id)
    dept = await db.get(Department, row.target_department_id) if row.target_department_id else None
    pos = await db.get(Position, row.target_position_id) if row.target_position_id else None
    writable = principal.has_permission('employee:write')
    if writable and row.business_type == 'transfer':
        try:
            await access.require_department(db, row.target_department_id)
        except NotFound:
            writable = False
    result = view(row)
    result['cancellation_reason'] = display_value(result['cancellation_reason'],
        field_mode(principal, 'employee:view_other_sensitive', 'personnel'))
    return {**result, 'employee_name': emp.name,
            'target_department_name': dept.name if dept else None, 'target_position_name': pos.name if pos else None,
            'can_apply': writable and row.status == 'pending' and row.effective_date <= shanghai_today(),
            'can_cancel': writable and row.status in ('pending', 'needs_review')}


@router.get('/hr/personnel-effects')
async def list_personnel_effects(db: DbSession, principal: CurrentPrincipal,
        status: str | None = Query(default=None, pattern='^(pending|applied|needs_review|cancelled)$'),
        page: int = Query(default=1, ge=1, le=2147483647),
        page_size: int = Query(default=20, ge=1, le=100)):
    from app.models.personnel_effect import PersonnelApprovalEffect as Effect
    from app.services.personnel_approval_effects import shanghai_today
    from sqlalchemy import case
    if not principal.has_permission('employee:read'):
        raise Forbidden('employee:read')
    require_personnel_fields(principal, {'effective_date': shanghai_today()})
    access = await employee_access(db, principal)
    predicate = [Effect.employee_id.in_(access.employee_ids())]
    if status is not None:
        predicate.append(Effect.status == status)
    total = await db.scalar(select(func.count()).select_from(Effect).where(*predicate))
    rows = (await db.scalars(select(Effect).where(*predicate).order_by(
        case((Effect.status == 'needs_review', 0), else_=1), Effect.effective_date, Effect.id)
        .offset((page - 1) * page_size).limit(page_size))).all()
    return {'items': [await _effect_view(db, principal, access, row) for row in rows],
            'total': total, 'page': page, 'page_size': page_size, 'as_of': shanghai_today().isoformat()}


@router.post('/hr/personnel-effects/{effect_id}/apply')
async def apply_personnel_effect(effect_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    from app.models.personnel_effect import PersonnelApprovalEffect
    from app.services.personnel_approval_effects import apply_effect
    row = await db.get(PersonnelApprovalEffect, effect_id)
    if row is None:
        raise NotFound('人事安排不存在或无权办理')
    await _effect_access(db, principal, row, write=True)
    row = await apply_effect(db, effect_id)
    await db.flush()
    await _current_employee_access(request, db, principal)
    await _effect_access(db, principal, row, write=True)
    access = await employee_access(db, principal)
    result = await _effect_view(db, principal, access, row)
    await db.commit()
    return result


@router.post('/hr/personnel-effects/{effect_id}/cancel')
async def cancel_personnel_effect(effect_id: int, payload: PersonnelEffectCancellation,
                                  request: Request, db: DbSession, principal: CurrentPrincipal):
    from app.models.personnel_effect import PersonnelApprovalEffect
    from app.models.approval import FlowInstance
    from app.services.attendance_freshness import lock_sources
    from app.api.auth import ApiError
    if not payload.reason.strip():
        raise ApiError('PERSONNEL_REASON_REQUIRED', '请填写取消原安排的原因', status=422)
    row = await db.get(PersonnelApprovalEffect, effect_id)
    if row is None:
        raise NotFound('人事安排不存在或无权办理')
    await _effect_access(db, principal, row, write=True)
    await lock_sources(db)
    await db.scalar(select(FlowInstance).where(FlowInstance.id == row.instance_id).with_for_update())
    row = await db.scalar(select(PersonnelApprovalEffect).where(PersonnelApprovalEffect.id == effect_id)
        .with_for_update().execution_options(populate_existing=True))
    if row.status not in ('pending', 'needs_review'):
        raise ApiError('PERSONNEL_NOT_CANCELLABLE', '这项安排已办理或已取消，不能再次取消；原审批和办理记录保留', status=409)
    if row.business_type == 'resign':
        from app.services.approval_completion import CompletionError
        from app.services.personnel_approval_effects import cancel_departure_dates
        try:
            await cancel_departure_dates(db, row)
        except CompletionError as exc:
            raise ApiError('DEPARTURE_REVIEW_REQUIRED', str(exc), status=409)
    row.status, row.message = 'cancelled', '原待生效安排已取消，原审批保留；如需变更，请重新提交审批。'
    row.cancelled_by, row.cancellation_reason = principal.user_id, payload.reason.strip()
    await db.flush()
    await _current_employee_access(request, db, principal)
    access = await _effect_access(db, principal, row, write=True)
    result = await _effect_view(db, principal, access, row)
    await db.commit()
    return result
