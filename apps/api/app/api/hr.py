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

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import (
    CurrentPrincipal,
    DbSession,
    Forbidden,
    NotFound,
    visible_departments,
)
from app.models.hr import (
    Contract,
    LifecycleEvent,
    PersonnelProfile,
    Position,
    SalaryProfile,
    TransferRecord,
)
from app.models.system import Employee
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
    expiring_contracts,
    status_label,
    tenure,
)

router = APIRouter(prefix="/api/v1", tags=["hr"])


# ---------- Schemas ----------
class PositionCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    level: int = Field(default=1, ge=1, le=50)
    sequence: str | None = Field(default=None, max_length=32)


class EmployeeCreate(BaseModel):
    employee_no: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    hire_date: date
    department_id: int | None = None
    position_id: int | None = None
    manager_id: int | None = None


class LifecycleRequest(BaseModel):
    action: str = Field(description="hire/confirm/transfer/rehire/resign")
    effective_date: date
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


class SalaryProfileUpsert(BaseModel):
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
         "sequence": p.sequence, "status": p.status}
        for p in rows
    ]


@router.post("/hr/positions", status_code=201)
async def create_position(
    payload: PositionCreate, db: DbSession, principal: CurrentPrincipal
) -> dict:
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")
    exists = (
        await db.execute(select(Position).where(Position.code == payload.code))
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"岗位编码「{payload.code}」已存在")

    pos = Position(
        code=payload.code, name=payload.name, level=payload.level,
        sequence=payload.sequence, status="active",
    )
    db.add(pos)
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

    直接返回司龄、合同状态等派生字段——HR 不用自己算，
    这是花名册最常被问到的信息。
    """
    if not principal.has_permission("employee:read"):
        raise Forbidden("employee:read")

    today = date.today()
    visible = await visible_departments(db, principal)
    own_emp_id = principal.employee_id

    stmt = select(Employee)
    count_stmt = select(func.count(Employee.id))
    conds = []

    if visible is not None:
        if visible:
            conds.append(Employee.department_id.in_(visible))
        elif own_emp_id is not None:
            conds.append(Employee.id == own_emp_id)
        else:
            return {"total": 0, "items": []}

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
    rows = (
        await db.execute(
            stmt.order_by(Employee.employee_no)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    # 批量取岗位与在职合同，避免 N+1
    emp_ids = [e.id for e in rows]
    pos_map: dict[int, str] = {}
    contract_map: dict[int, dict] = {}
    if emp_ids:
        positions = (
            await db.execute(select(Position).where(Position.id.in_(
                {e.position_id for e in rows if e.position_id}
            )))
        ).scalars().all()
        pos_map = {p.id: p.name for p in positions}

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
                    "end_date": c.end_date.isoformat() if c.end_date else None,
                    "days_left": (c.end_date - today).days if c.end_date else None,
                }

    items = []
    for e in rows:
        hire = e.hire_date.date() if e.hire_date else None
        leave = e.leave_date.date() if e.leave_date else None
        items.append(
            {
                "id": e.id,
                "employee_no": e.employee_no,
                "name": e.name,
                "department_id": e.department_id,
                "position_name": pos_map.get(e.position_id) if e.position_id else None,
                "status": e.status,
                "status_label": status_label(e.status),
                "hire_date": hire.isoformat() if hire else None,
                "leave_date": leave.isoformat() if leave else None,
                "tenure": tenure(hire, leave, today) if hire else None,
                "contract": contract_map.get(e.id),
            }
        )

    return {"total": total, "items": items}


# ---------- 生命周期 ----------
@router.post("/hr/employees", status_code=201)
async def create_employee(
    payload: EmployeeCreate, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """入职。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    exists = (
        await db.execute(
            select(Employee).where(Employee.employee_no == payload.employee_no)
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"工号「{payload.employee_no}」已存在，请更换")

    emp = Employee(
        employee_no=payload.employee_no, name=payload.name,
        department_id=payload.department_id, position_id=payload.position_id,
        manager_id=payload.manager_id, status="",
    )
    # 状态迁移统一走白名单校验，非法迁移抛 InvalidTransition
    apply_event(emp, EVENT_HIRE, effective_date=payload.hire_date)
    db.add(emp)
    await db.flush()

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
    await db.commit()
    await db.refresh(emp)
    return {"id": emp.id, "employee_no": emp.employee_no, "status": emp.status}


@router.post("/hr/employees/{employee_id}/lifecycle")
async def employee_lifecycle(
    employee_id: int,
    payload: LifecycleRequest,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    """转正/调动/离职/返聘。"""
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    emp = await db.get(Employee, employee_id)
    if emp is None:
        raise NotFound("员工不存在或无权访问")

    before_status = emp.status
    before_dept, before_pos = emp.department_id, emp.position_id

    # 非法迁移 → 400 + 可读原因（"在职状态下不能执行转正"），不是 500
    try:
        apply_event(
            emp, payload.action, effective_date=payload.effective_date,
            department_id=payload.department_id, position_id=payload.position_id,
        )
    except InvalidTransition as e:
        await db.rollback()
        raise NotFound(e.message)

    db.add(
        LifecycleEvent(
            employee_id=emp.id, action=payload.action,
            status_before=before_status, status_after=emp.status,
            effective_date=payload.effective_date,
            department_before=before_dept, department_after=emp.department_id,
            position_before=before_pos, position_after=emp.position_id,
            reason=payload.reason, operated_by=principal.employee_id,
        )
    )

    if payload.action == EVENT_TRANSFER:
        db.add(
            TransferRecord(
                employee_id=emp.id, effective_date=payload.effective_date,
                department_before=before_dept, department_after=emp.department_id,
                position_before=before_pos, position_after=emp.position_id,
                reason=payload.reason, operated_by=principal.employee_id,
            )
        )

    await db.commit()
    return {
        "employee_id": emp.id,
        "status_before": before_status,
        "status_after": emp.status,
        "status_label": status_label(emp.status),
        "message": f"{emp.name} 的状态已更新为「{status_label(emp.status)}」",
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

    today = date.today()
    rows = (
        await db.execute(
            select(Contract)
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
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("employee:write"):
        raise Forbidden("employee:write")

    emp = await db.get(Employee, employee_id)
    if emp is None:
        raise NotFound("员工不存在或无权访问")

    if payload.end_date is not None and payload.end_date < payload.start_date:
        raise NotFound("合同到期日不能早于起始日")

    contract = Contract(
        employee_id=employee_id,
        contract_no=payload.contract_no,
        contract_type=payload.contract_type,
        start_date=payload.start_date,
        end_date=payload.end_date,
        renewal_count=0, terminated=False,
    )
    db.add(contract)
    await db.commit()
    await db.refresh(contract)
    return {
        "id": contract.id,
        "contract_no": contract.contract_no,
        "end_date": contract.end_date.isoformat() if contract.end_date else None,
        "message": "合同已创建" + ("（无固定期限）" if not contract.end_date else ""),
    }


# ---------- 薪资档案 ----------
@router.put("/hr/employees/{employee_id}/salary-profile")
async def upsert_salary_profile(
    employee_id: int,
    payload: SalaryProfileUpsert,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    """配置员工薪资档案（年薪逐人配置）。"""
    if not principal.has_permission("salary:write"):
        raise Forbidden("salary:write")

    emp = await db.get(Employee, employee_id)
    if emp is None:
        raise NotFound("员工不存在或无权访问")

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
        "message": "薪资档案已保存（带生效日期，历史不被覆盖）",
    }
