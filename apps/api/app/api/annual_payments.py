"""年度计划保存与历史；工资试算和锁定时另行核对采用。"""
import hashlib
import hmac
import json
from decimal import Decimal
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.api.hr import _current_employee_access, _salary_configuration_token, _salary_profile_values
from app.core.config import get_settings
from app.models.annual_payment import AnnualPaymentPlan
from app.models.hr import SalaryProfile
from app.models.system import Employee
from app.services.annual_payment_math import allocate_annual_amount
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode, require_visible

router = APIRouter(prefix='/api/v1/hr/employees', tags=['payroll'])


class MonthRatio(BaseModel):
    model_config = ConfigDict(extra='forbid')
    month: int = Field(ge=1, le=12, strict=True)
    ratio: Decimal = Field(gt=0, le=1, max_digits=9, decimal_places=8)


class PlanCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_configuration_token: str = Field(pattern=r'^[0-9a-f]{64}$')
    month_ratios: list[MonthRatio] = Field(min_length=1, max_length=12)
    reason: str = Field(min_length=1, max_length=500)
    opening_balance: dict | None = None
    prior_review_tokens: list[str] | None = Field(default=None, min_length=1, max_length=100)


def _signed(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return hmac.new(get_settings().SECRET_KEY.encode(), raw, hashlib.sha256).hexdigest()


def _values(row):
    return dict(employee_id=row.employee_id, year=row.year, version=row.version,
                month_ratios=row.month_ratios, salary_profiles=row.salary_profiles,
                reason=row.reason, created_by=row.created_by, opening_balance=row.opening_balance,
                **({'prior_reviews': row.prior_reviews} if getattr(row, 'prior_reviews', None) is not None else {}))


def _verify(rows):
    for number, row in enumerate(rows, 1):
        values=_values(row)
        old_values={k:v for k,v in values.items() if k!='opening_balance'}
        valid=hmac.compare_digest(row.digest,_signed(values)) or (row.opening_balance is None and hmac.compare_digest(row.digest,_signed(old_values)))
        if row.version != number or not valid:
            raise ApiError('ANNUAL_PLAN_REVIEW_REQUIRED', '年度发放记录无法完整核对，请联系HR检查', 409)


async def _state(db, eid, year):
    plans = list((await db.scalars(select(AnnualPaymentPlan).where(
        AnnualPaymentPlan.employee_id == eid, AnnualPaymentPlan.year == year)
        .order_by(AnnualPaymentPlan.version))).all())
    _verify(plans)
    profiles = list((await db.scalars(select(SalaryProfile).where(
        SalaryProfile.employee_id == eid).order_by(SalaryProfile.id))).all())
    from app.api.hr import _last_rehire
    salary_token = _salary_configuration_token(eid, profiles, await _last_rehire(db, eid))
    token = _signed(dict(employee_id=eid, year=year, salary_token=salary_token,
                        plans=[dict(id=row.id, **_values(row)) for row in plans]))
    return plans, profiles, token


@router.get('/{employee_id}/annual-payment-plans')
async def history(employee_id: int, db: DbSession, principal: CurrentPrincipal,
                  year: int = Query(ge=1900, le=9998),
                  page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    access = await employee_access(db, principal)
    person = await access.employee(db, employee_id)
    plans, profiles, token = await _state(db, employee_id, year)
    visible = field_mode(principal, 'payroll:view_amount', 'payroll') == 'visible'
    salary_values = [_salary_profile_values(row) for row in profiles]
    from app.models.payroll import PayrollDetail
    legacy=list((await db.scalars(select(PayrollDetail.period).where(PayrollDetail.employee_id==employee_id,
        PayrollDetail.period.startswith(f'{year}-'),PayrollDetail.status.in_(['locked','adjusted']),PayrollDetail.annual_payroll_basis.is_(None)))).all())
    from app.models.annual_payment import AnnualPayrollRecord
    from app.api.hr import _last_rehire
    rehire = await _last_rehire(db, employee_id)
    used=await db.scalar(select(AnnualPayrollRecord.id).where(AnnualPayrollRecord.employee_id==employee_id,
        AnnualPayrollRecord.period.startswith(f'{year}-')).limit(1))
    if rehire:
        legacy = [m for m in legacy if m >= rehire.effective_date.strftime('%Y-%m')]
    if visible and principal.has_permission('salary:write'):
        from app.services.annual_opening_adoption import external_months
        from app.services.annual_payment_projection import AnnualPaymentError
        try:
            legacy.extend(await external_months(db, employee_id, year,
                start=rehire.effective_date.strftime('%Y-%m') if rehire else None))
        except AnnualPaymentError as exc:
            raise ApiError('ANNUAL_OPENING_REQUIRED', str(exc), 409) from None
    items = []
    for row in list(reversed(plans))[(page-1)*page_size:page*page_size]:
        values = dict(id=row.id, **_values(row), created_at=row.created_at.isoformat(),
                      salary_source_changed=row.salary_profiles != salary_values)
        if values.pop('prior_reviews', None) and visible:
            values['prior_confirmed'] = True
        if not visible:
            for key in ['month_ratios', 'salary_profiles', 'reason', 'opening_balance']:
                values[key] = '***'
        items.append(values)
    extra = {}
    if rehire and visible and principal.has_permission('salary:write'):
        from app.services.annual_payroll import pending_prior_reviews
        reviews = await pending_prior_reviews(db, person, year, plans, profiles)
        if reviews:
            extra['prior_reviews'] = reviews
    return dict(total=len(plans), employee_id=employee_id, year=year, items=items, **extra,
                configuration_token=token, amounts_hidden=not visible,
                payroll_integration=True,legacy_through=max(legacy) if legacy else None,
                opening_required=bool(legacy) and (not plans or not isinstance(plans[-1].opening_balance,dict)
                    or plans[-1].opening_balance.get('through_period','')<max(legacy)),opening_locked=used is not None)


@router.post('/{employee_id}/annual-payment-plans', status_code=201)
async def create(employee_id: int, payload: PlanCreate, request: Request, db: DbSession,
                 principal: CurrentPrincipal, year: int = Query(ge=1900, le=9998)):
    if not principal.has_permission('salary:write'):
        raise Forbidden('salary:write')
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    reason = payload.reason.strip()
    if not reason or reason == '***':
        raise ApiError('ANNUAL_PLAN_INVALID', '请填写本次配置说明，不能使用遮挡内容', 422)
    try:
        allocate_annual_amount(Decimal('0.00'), [(r.month, r.ratio) for r in payload.month_ratios])
    except ValueError as exc:
        raise ApiError('ANNUAL_PLAN_INVALID', str(exc), 422) from None
    from app.services.annual_payroll import checked_opening
    try: opening=checked_opening(payload.opening_balance,year,employee_id)
    except ValueError as exc:raise ApiError('ANNUAL_OPENING_INVALID',str(exc),422) from None
    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    await db.execute(select(Employee.id).where(Employee.id == employee_id).with_for_update(key_share=True))
    access = await _current_employee_access(request, db, principal)
    person = await access.employee(db, employee_id)
    plans, profiles, token = await _state(db, employee_id, year)
    from app.models.annual_payment import AnnualPayrollRecord
    from app.api.hr import _last_rehire
    rehire = await _last_rehire(db, employee_id)
    used=await db.scalar(select(AnnualPayrollRecord.id).where(AnnualPayrollRecord.employee_id==employee_id,
        AnnualPayrollRecord.period.startswith(f'{year}-')).limit(1))
    if used is not None and opening!=(plans[-1].opening_balance if plans else None):
        raise ApiError('ANNUAL_OPENING_USED','本年已有工资采用记录，不能改写期初接续，请通过调整处理',409)
    if not hmac.compare_digest(token, payload.expected_configuration_token):
        raise ApiError('ANNUAL_PLAN_CHANGED', '年度计划或薪资档案已变化，请重新打开核对后再保存', 409)
    from app.models.payroll import PayrollDetail
    legacy=list((await db.scalars(select(PayrollDetail.period).where(PayrollDetail.employee_id==employee_id,
        PayrollDetail.period.startswith(f'{year}-'),PayrollDetail.status.in_(['locked','adjusted']),PayrollDetail.annual_payroll_basis.is_(None)))).all())
    if rehire:
        legacy = [m for m in legacy if m >= rehire.effective_date.strftime('%Y-%m')]
        if year >= rehire.effective_date.year:
            from app.services.annual_payroll import confirmed_rehire_profiles
            try:
                confirmed_rehire_profiles(profiles, rehire)
            except ValueError as exc:
                raise ApiError('ANNUAL_SALARY_REQUIRED', str(exc), 409) from None
    from app.services.annual_opening_adoption import require_coverage
    from app.services.annual_payment_projection import AnnualPaymentError
    try:
        await require_coverage(db, employee_id, year, opening,
                               start=rehire.effective_date.strftime('%Y-%m') if rehire else None)
    except AnnualPaymentError as exc:
        raise ApiError('ANNUAL_OPENING_REQUIRED', str(exc), 409) from None
    if legacy and (opening is None or opening['through_period']<max(legacy)):
        raise ApiError('ANNUAL_OPENING_REQUIRED','本年已有旧锁定工资，请先核对接续月份、已发年度款和待扣明细',409)
    if not any(p.status == 'active' and p.annual_salary is not None for p in profiles):
        raise ApiError('ANNUAL_SALARY_REQUIRED', '请先保存有效的年薪档案，再配置发放月份', 409)
    reviews = None
    if payload.prior_review_tokens is not None:
        from app.services.annual_payroll import pending_prior_reviews
        reviews = await pending_prior_reviews(db, person, year, plans, profiles) if rehire else []
        if not reviews or payload.prior_review_tokens != [r['review_token'] for r in reviews]:
            raise ApiError('ANNUAL_PLAN_CHANGED', '原任期的工资或计划有变化，请重新打开核对。', 409)
    row = AnnualPaymentPlan(employee_id=employee_id, year=year, version=len(plans)+1, prior_reviews=reviews,
        month_ratios=[dict(month=r.month, ratio=str(r.ratio)) for r in sorted(payload.month_ratios, key=lambda r:r.month)],
        salary_profiles=[_salary_profile_values(p) for p in profiles], reason=reason,
        created_by=principal.user_id, opening_balance=opening)
    row.digest = _signed(_values(row))
    db.add(row)
    await db.flush()
    fresh = await _current_employee_access(request, db, principal)
    await fresh.employee(db, employee_id)
    await db.commit()
    return dict(id=row.id, version=row.version, employee_id=employee_id, year=year,
                message='年度发放计划已保存，旧记录保留。后续工资试算会核对采用，保存计划不会直接发薪。')
