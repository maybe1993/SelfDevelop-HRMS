"""W6 社保福利 API：参保地政策、员工参保、算薪联动查询。

权限模型：
- 政策/参保配置：insurance:write（HR）
- 查看政策与参保：insurance:read
- 算薪联动是内部装配（payroll:calculate 已把关），不单开权限

错误设计：配置问题（缺险种/区间空洞）在**保存时报**，
算薪联动只处理"没配置"——两者给 HR 的修复路径不同。
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.services.employee_access import employee_access
from app.core.login_access import current_login
from app.services.attendance_freshness import lock_employees
from app.services.field_visibility import insurance_personal_view, require_visible
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.system import Employee
from app.services.insurance import (
    KIND_LABELS,
    InsuranceConfigError,
    assemble_policy,
    calc_employee_insurance,
    hit_enrollment,
    pick_policy,
    validate_policy_rates,
)

router = APIRouter(prefix="/api/v1", tags=["insurance"])


async def _check_insurance_write(request: Request, db) -> None:
    # 费率、参保引用及删除关联的实际等待也必须结束后，才能确认本次登录仍有效。
    await db.flush()
    await current_login(request, db, lock=True)


class PolicyCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    effective_from: date
    remark: str | None = Field(default=None, max_length=500)


class RateIn(BaseModel):
    kind: str
    employee_rate: Decimal
    employer_rate: Decimal
    base_floor: Decimal
    base_ceiling: Decimal


class PolicyWithRatesCreate(BaseModel):
    policy: PolicyCreate
    rates: list[RateIn] = Field(min_length=1, max_length=6)


class EnrollmentCreate(BaseModel):
    employee_id: int
    policy_id: int
    effective_from: date
    declared_base: Decimal = Field(gt=0)
    remark: str | None = Field(default=None, max_length=500)


@router.get("/insurance/policies", response_model=list[dict])
async def list_policies(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    if not principal.has_permission("insurance:read"):
        raise Forbidden("insurance:read")

    policies = (
        await db.execute(
            select(SiPolicy).order_by(SiPolicy.code, SiPolicy.effective_from.desc())
        )
    ).scalars().all()
    rates = (
        await db.execute(select(SiPolicyRate))
    ).scalars().all()
    by_policy: dict[int, list] = {}
    for r in rates:
        by_policy.setdefault(r.policy_id, []).append(r)

    return [
        {
            "id": p.id, "code": p.code, "name": p.name,
            "effective_from": p.effective_from.isoformat(),
            "status": p.status,
            "rates": [
                {
                    "kind": r.kind, "kind_label": KIND_LABELS.get(r.kind, r.kind),
                    "employee_rate": str(r.employee_rate),
                    "employer_rate": str(r.employer_rate),
                    "base_floor": str(r.base_floor),
                    "base_ceiling": str(r.base_ceiling),
                }
                for r in by_policy.get(p.id, [])
            ],
        }
        for p in policies
    ]


@router.post("/insurance/policies", status_code=201)
async def create_policy(
    payload: PolicyWithRatesCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """创建政策版本（含全部险种费率）。

    配置不完整直接拒绝——算薪时的阻断成本远高于保存时的校验。
    """
    if not principal.has_permission("insurance:write"):
        raise Forbidden("insurance:write")

    try:
        validate_policy_rates(
            [
                (r.kind, r.employee_rate, r.employer_rate, r.base_floor, r.base_ceiling)
                for r in payload.rates
            ]
        )
    except InsuranceConfigError as e:
        raise NotFound(e.message)

    exists = (
        await db.execute(
            select(SiPolicy).where(
                SiPolicy.code == payload.policy.code,
                SiPolicy.effective_from == payload.policy.effective_from,
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(
            f"参保地「{payload.policy.code}」在 {payload.policy.effective_from} "
            f"已有政策版本，请更换生效日期或编码"
        )

    p = SiPolicy(
        code=payload.policy.code,
        name=payload.policy.name,
        effective_from=payload.policy.effective_from,
        remark=payload.policy.remark,
    )
    db.add(p)
    await db.flush()
    for r in payload.rates:
        db.add(SiPolicyRate(
            policy_id=p.id, kind=r.kind,
            employee_rate=r.employee_rate, employer_rate=r.employer_rate,
            base_floor=r.base_floor, base_ceiling=r.base_ceiling,
        ))
    await _check_insurance_write(request, db)
    await db.commit()
    return {
        "policy_id": p.id,
        "message": f"参保地政策「{p.name}」已创建（{len(payload.rates)} 个险种）。",
    }


# ---------- W11：政策与费率修改（用户反馈⑥ 社保政策无法修改） ----------

class RateUpdate(BaseModel):
    """单个险种费率的新值。kind 定位，字段可选（只改传了的）。"""

    kind: str
    employee_rate: Decimal | None = None
    employer_rate: Decimal | None = None
    base_floor: Decimal | None = None
    base_ceiling: Decimal | None = None


class PolicyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    remark: str | None = Field(default=None, max_length=500)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")
    rates: list[RateUpdate] = Field(default_factory=list, max_length=6)


def _validate_rate_rows(rows: list[SiPolicyRate]) -> None:
    """复用服务的校验规则，检查整组费率（改完后必须仍然自洽）。"""
    try:
        validate_policy_rates([
            (r.kind, r.employee_rate, r.employer_rate, r.base_floor, r.base_ceiling)
            for r in rows
        ])
    except InsuranceConfigError as e:
        raise NotFound(e.message)


@router.put("/insurance/policies/{policy_id}", response_model=dict)
async def update_policy(
    policy_id: int, payload: PolicyUpdate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """修改政策名称/备注/状态与费率。

    已被参保引用的政策允许改**费率**吗？——不允许静默改历史，
    但本系统的参保记录在算薪时按"政策生效日期"取数快照，
    修改费率会影响后续月份试算。这里给出明确提示并放行（HR 自己决定），
    锁定后的工资单不受影响（金额已快照）。
    """
    if not principal.has_permission("insurance:write"):
        raise Forbidden("insurance:write")

    p = await db.get(SiPolicy, policy_id)
    if p is None:
        raise NotFound("参保地政策不存在")

    if payload.name is not None:
        p.name = payload.name
    if payload.remark is not None:
        p.remark = payload.remark
    if payload.status is not None:
        p.status = payload.status

    rates = {
        r.kind: r
        for r in (
            await db.execute(
                select(SiPolicyRate).where(SiPolicyRate.policy_id == policy_id)
            )
        ).scalars().all()
    }

    changed = False
    for ru in payload.rates:
        row = rates.get(ru.kind)
        if row is None:
            raise NotFound(f"险种「{ru.kind}」在该政策下不存在，无法修改")
        if ru.employee_rate is not None:
            row.employee_rate = ru.employee_rate
            changed = True
        if ru.employer_rate is not None:
            row.employer_rate = ru.employer_rate
            changed = True
        if ru.base_floor is not None:
            row.base_floor = ru.base_floor
            changed = True
        if ru.base_ceiling is not None:
            row.base_ceiling = ru.base_ceiling
            changed = True

    if changed:
        _validate_rate_rows(list(rates.values()))

    await _check_insurance_write(request, db)
    await db.commit()
    return {
        "policy_id": p.id,
        "message": f"政策「{p.name}」已保存。"
                   + ("修改后的费率将用于后续试算；已锁定的工资单不受影响。" if changed else ""),
    }


@router.delete("/insurance/policies/{policy_id}", response_model=dict)
async def delete_policy(
    policy_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """删除政策。被员工参保引用时拒绝（历史不能悬空）。"""
    if not principal.has_permission("insurance:write"):
        raise Forbidden("insurance:write")

    p = await db.get(SiPolicy, policy_id)
    if p is None:
        raise NotFound("参保地政策不存在")

    in_use = (
        await db.execute(
            select(func.count(EmployeeInsurance.id)).where(
                EmployeeInsurance.policy_id == policy_id,
                EmployeeInsurance.status == "active",
            )
        )
    ).scalar_one()
    if in_use:
        raise NotFound(
            f"该政策正被 {in_use} 名员工的参保记录引用，无法删除。"
            "可将其停用（status=disabled），停用后不再用于新建参保。"
        )

    await db.delete(p)
    await _check_insurance_write(request, db)
    await db.commit()
    return {"message": f"政策「{p.name}」已删除。"}


@router.get("/insurance/enrollments", response_model=list[dict])
async def list_enrollments(
    db: DbSession, principal: CurrentPrincipal,
    employee_id: int | None = Query(default=None),
) -> list[dict]:
    if not principal.has_permission("insurance:read"):
        raise Forbidden("insurance:read")

    access = await employee_access(db, principal)
    stmt = (
        select(EmployeeInsurance, Employee, SiPolicy)
        .join(Employee, Employee.id == EmployeeInsurance.employee_id)
        .where(access.predicate())
        .join(SiPolicy, SiPolicy.id == EmployeeInsurance.policy_id)
        .order_by(EmployeeInsurance.employee_id, EmployeeInsurance.effective_from.desc())
    )
    if employee_id:
        stmt = stmt.where(EmployeeInsurance.employee_id == employee_id)
    rows = (await db.execute(stmt)).all()

    return insurance_personal_view([
        {
            "id": ei.id,
            "employee_id": ei.employee_id,
            "employee_name": emp.name,
            "employee_no": emp.employee_no,
            "policy_id": ei.policy_id,
            "policy_name": f"{pol.name}（自 {pol.effective_from}）",
            "effective_from": ei.effective_from.isoformat(),
            "effective_to": ei.effective_to.isoformat() if ei.effective_to else None,
            "declared_base": str(ei.declared_base),
            "base_year": ei.base_year,
            "status": ei.status,
        }
        for ei, emp, pol in rows
    ], principal)


@router.post("/insurance/enrollments", status_code=201)
async def create_enrollment(
    payload: EnrollmentCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """为员工建参保（区间制）。与既有区间重叠直接拒绝。"""
    if not principal.has_permission("insurance:write"):
        raise Forbidden("insurance:write")

    require_visible(principal, 'insurance:view_base', 'insurance')
    access = await employee_access(db, principal)
    emp = await access.employee(db, payload.employee_id)
    # 新记录没有截止日期，同一员工的新建、结束先后核对完整区间。
    await lock_employees(db, [emp.id], no_key=True)
    policy = await db.scalar(select(SiPolicy).where(SiPolicy.id == payload.policy_id)
                             .with_for_update(read=True).execution_options(populate_existing=True))
    if policy is None:
        raise NotFound("参保地政策不存在")
    if policy.status != "active":
        raise NotFound("这项参保政策已停用，请选择仍在使用的政策。")
    if payload.effective_from < policy.effective_from:
        raise NotFound(
            f"参保开始日期（{payload.effective_from}）早于政策生效日"
            f"（{policy.effective_from}）——该日期还没有可用的政策版本。"
        )

    existing = (
        await db.execute(
            select(EmployeeInsurance).where(
                EmployeeInsurance.employee_id == payload.employee_id,
                EmployeeInsurance.status == "active",
            )
        )
    ).scalars().all()
    for e in existing:
        if e.effective_to is None or e.effective_to > max(e.effective_from, payload.effective_from):
            raise NotFound(
                f"新参保会与 {e.effective_from} 开始的参保记录重叠。"
                "请先核对原记录的起止日期，再办理新参保。"
            )

    ei = EmployeeInsurance(
        employee_id=payload.employee_id,
        policy_id=payload.policy_id,
        effective_from=payload.effective_from,
        declared_base=payload.declared_base,
        base_year=payload.effective_from.year,
        remark=payload.remark,
    )
    db.add(ei)
    await _check_insurance_write(request, db)
    require_visible(principal, 'insurance:view_base', 'insurance')
    access = await employee_access(db, principal)
    emp = await access.employee(db, payload.employee_id)
    await db.commit()
    return {
        "enrollment_id": ei.id,
        "message": f"已为「{emp.name}」建立参保（{policy.name}）。",
    }


@router.post("/insurance/enrollments/{enrollment_id}/close", response_model=dict)
async def close_enrollment(
    enrollment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
    effective_to: date = Query(...),
) -> dict:
    """结束参保区间（增减员）。历史保留，不删。"""
    if not principal.has_permission("insurance:write"):
        raise Forbidden("insurance:write")

    access = await employee_access(db, principal)
    ei = await access.record(db, EmployeeInsurance, enrollment_id, "参保记录不存在或无权访问")
    await lock_employees(db, [ei.employee_id], no_key=True)
    await db.scalar(select(EmployeeInsurance).where(EmployeeInsurance.id == enrollment_id)
        .with_for_update().execution_options(populate_existing=True))
    # 等业务记录可用后复核当前登录，再按当前人员范围读取原参保。
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    ei = await access.record(db, EmployeeInsurance, enrollment_id, "参保记录不存在或无权访问")
    if ei.effective_to is not None:
        return {
            "enrollment_id": ei.id,
            "message": "该参保记录此前已结束，本次未做修改。",
            "idempotent": True,
        }
    if effective_to < ei.effective_from:
        raise NotFound("结束日期不能早于开始日期")

    ei.effective_to = effective_to
    await db.commit()
    return {
        "enrollment_id": ei.id,
        "message": f"参保已于 {effective_to} 结束，之后月份算薪将按未参保阻断。",
        "idempotent": False,
    }


@router.post("/insurance/preview", response_model=list[dict])
async def preview_month(
    db: DbSession, principal: CurrentPrincipal,
    period: str = Query(pattern=r"^\d{4}-\d{2}$"),
) -> list[dict]:
    """试算某月全员社保（不落库）。

    HR 在算薪前用这个看"这个月社保要扣多少、谁的配置有问题"。
    配置有问题的员工**单独列出原因**，不阻断其他人的预览。
    """
    if not principal.has_permission("insurance:read"):
        raise Forbidden("insurance:read")

    year, month = int(period[:4]), int(period[5:7])
    if not 1 <= month <= 12:
        raise NotFound(f"期间非法：{period}")
    # 结算日：期间最后一天（当月在职即按当月参保）
    if month == 12:
        settle = date(year, 12, 31)
    else:
        settle = date(year, month + 1, 1).fromordinal(
            date(year, month + 1, 1).toordinal() - 1
        )

    access = await employee_access(db, principal)
    emps = (
        await db.execute(select(Employee).where(Employee.status != "left", access.predicate()))
    ).scalars().all()
    enrollments = (
        await db.execute(
            select(EmployeeInsurance).where(EmployeeInsurance.status == "active", EmployeeInsurance.employee_id.in_(access.employee_ids()))
        )
    ).scalars().all()
    policies = (await db.execute(select(SiPolicy))).scalars().all()
    rate_rows = (await db.execute(select(SiPolicyRate))).scalars().all()

    policies_by_code: dict[str, list] = {}
    for p in policies:
        policies_by_code.setdefault(p.code, []).append(p)
    rates_by_policy: dict[int, list] = {}
    for r in rate_rows:
        rates_by_policy.setdefault(r.policy_id, []).append(r)

    out: list[dict] = []
    for emp in emps:
        enr = hit_enrollment(enrollments, emp.id, settle)
        if enr is None:
            out.append({
                "employee_id": emp.id, "employee_name": emp.name,
                "employee_no": emp.employee_no,
                "ok": False,
                "problem": f"{settle.year}年{settle.month}月没有覆盖的参保记录，请先配置参保。",
            })
            continue
        pol = pick_policy(policies_by_code.get(
            (await db.get(SiPolicy, enr.policy_id)).code, []
        ), settle)
        if pol is None:
            out.append({
                "employee_id": emp.id, "employee_name": emp.name,
                "employee_no": emp.employee_no,
                "ok": False,
                "problem": "参保政策在结算日还没有生效版本，请检查政策生效日期。",
            })
            continue

        try:
            policy_obj = assemble_policy(pol, rates_by_policy.get(pol.id, []))
            result = calc_employee_insurance(
                policy=policy_obj, declared_base=Decimal(enr.declared_base)
            )
        except InsuranceConfigError as e:
            out.append({
                "employee_id": emp.id, "employee_name": emp.name,
                "employee_no": emp.employee_no, "ok": False, "problem": e.message,
            })
            continue

        out.append({
            "employee_id": emp.id, "employee_name": emp.name,
            "employee_no": emp.employee_no,
            "ok": True,
            "policy_name": pol.name,
            **result,
        })
    return insurance_personal_view(out, principal)
