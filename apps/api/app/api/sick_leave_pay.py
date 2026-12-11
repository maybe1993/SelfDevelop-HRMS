"""HR 维护病假工资规则，薪资专员核定员工的工龄和基数。"""
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.core.login_access import current_login
from app.models.insurance import SiPolicy
from app.models.sick_leave_pay import SickLeavePayAssessment, SickLeavePayBand, SickLeavePayRule
from app.services.attendance_freshness import lock_employees, lock_sources
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.sick_leave_pay import (
    SickLeavePayBandSpec, SickLeavePayConfigError, save_employee_assessment, save_region_rule,
)


router = APIRouter(prefix='/api/v1/payroll/sick-leave', tags=['sick-leave-pay'])
RULES = 'payroll:sick_leave_rule_manage'
ASSESS = 'payroll:sick_leave_assess'


class RuleBandInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    service_from_months: int = Field(ge=0, strict=True)
    service_to_months: int | None = Field(default=None, gt=0, strict=True)
    duration_from_days: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=6)
    duration_to_days: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=6)
    pay_percent: Decimal = Field(ge=0, max_digits=12, decimal_places=4)

    def to_rule_band(self):
        return SickLeavePayBandSpec(self.service_from_months, self.service_to_months,
                                   self.duration_from_days, self.duration_to_days, self.pay_percent / 100)


class RuleInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    policy_code: str = Field(min_length=1, max_length=32)
    effective_from: date
    duration_mode: Literal['continuous', 'calendar_year', 'none']
    bands: list[RuleBandInput] = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    expected_version_id: int | None = Field(gt=0, strict=True)


class AssessmentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    effective_from: date
    service_months: int = Field(ge=0, strict=True)
    monthly_base: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    source: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)
    expected_version_id: int | None = Field(gt=0, strict=True)


async def authorize(db, principal, code):
    for required in ('payroll:read', code):
        if not principal.has_permission(required):
            raise Forbidden(required)
    access = await employee_access(db, principal)
    if code == RULES:
        if not access.unrestricted:
            raise Forbidden(code, '地区规则会用于全公司，请联系系统管理员开通全公司管理范围。')
    else:
        require_visible(principal, 'payroll:view_amount', 'payroll')
    return access


async def authorize_save(request, db, principal, code, employee_id=None):
    await lock_sources(db)
    people = {value for value in (employee_id, principal.employee_id) if value is not None}
    if people:
        await lock_employees(db, people, no_key=True)
    await current_login(request, db, lock=True)
    access = await authorize(db, principal, code)
    if employee_id is not None:
        await access.require_ids(db, [employee_id])


async def rule_views(db, rows):
    rule_ids = [rule.id for rule in rows]
    bands = {rule_id: [] for rule_id in rule_ids}
    if rule_ids:
        B = SickLeavePayBand
        for band in (await db.scalars(select(B).where(B.rule_id.in_(rule_ids))
                      .order_by(B.service_from_months, B.duration_from_days, B.id))).all():
            bands[band.rule_id].append(dict(service_from_months=band.service_from_months,
                service_to_months=band.service_to_months, duration_from_days=str(band.duration_from_days),
                duration_to_days=str(band.duration_to_days) if band.duration_to_days is not None else None,
                pay_percent=format((band.pay_ratio * 100).normalize(), 'f')))
    return [dict(id=rule.id, policy_code=rule.policy_code, effective_from=rule.effective_from,
                 version=rule.version, duration_mode=rule.duration_mode, reason=rule.reason,
                 actor_id=rule.created_by, bands=bands[rule.id]) for rule in rows]


def assessment_view(row):
    return dict(id=row.id, employee_id=row.employee_id, effective_from=row.effective_from, version=row.version,
                service_months=row.service_months, monthly_base=str(row.monthly_base), source=row.source,
                reason=row.reason, actor_id=row.created_by)


@router.get('/regions')
async def list_regions(response: Response, db: DbSession, principal: CurrentPrincipal,
                       limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)):
    await authorize(db, principal, RULES)
    selected = (select(SiPolicy.code, SiPolicy.name).distinct(SiPolicy.code)
                .order_by(SiPolicy.code, SiPolicy.effective_from.desc()).offset(offset).limit(limit + 1))
    rows = (await db.execute(selected)).all()
    response.headers['Cache-Control'] = 'private, no-store'
    return dict(items=[dict(code=row.code, name=row.name) for row in rows[:limit]], has_more=len(rows) > limit)


@router.get('/rules')
async def list_rules(response: Response, db: DbSession, principal: CurrentPrincipal,
                     policy_code: str = Query(min_length=1, max_length=32),
                     limit: int = Query(25, ge=1, le=50), offset: int = Query(0, ge=0)):
    await authorize(db, principal, RULES)
    R = SickLeavePayRule
    rows = (await db.scalars(select(R).where(R.policy_code == policy_code)
            .order_by(R.effective_from.desc(), R.version.desc()).offset(offset).limit(limit + 1))).all()
    response.headers['Cache-Control'] = 'private, no-store'
    return dict(items=await rule_views(db, rows[:limit]), has_more=len(rows) > limit)


@router.post('/rules', status_code=201)
async def create_rule(payload: RuleInput, request: Request, response: Response, db: DbSession,
                      principal: CurrentPrincipal):
    await authorize(db, principal, RULES)
    await authorize_save(request, db, principal, RULES)
    try:
        rule = await save_region_rule(db, policy_code=payload.policy_code, effective_from=payload.effective_from,
            duration_mode=payload.duration_mode, bands=[row.to_rule_band() for row in payload.bands],
            reason=payload.reason, actor_id=principal.user_id, expected_version_id=payload.expected_version_id)
    except SickLeavePayConfigError as exc:
        await db.rollback()
        raise ApiError('SICK_LEAVE_RULE_NEEDS_REVIEW', str(exc), 409) from None
    result = (await rule_views(db, [rule]))[0]
    await db.commit()
    response.headers['Cache-Control'] = 'private, no-store'
    return result


@router.get('/employees/{employee_id}/assessments')
async def list_assessments(employee_id: int, response: Response, db: DbSession, principal: CurrentPrincipal,
                           limit: int = Query(25, ge=1, le=50), offset: int = Query(0, ge=0)):
    access = await authorize(db, principal, ASSESS)
    await access.require_ids(db, [employee_id])
    A = SickLeavePayAssessment
    rows = (await db.scalars(select(A).where(A.employee_id == employee_id)
            .order_by(A.effective_from.desc(), A.version.desc()).offset(offset).limit(limit + 1))).all()
    response.headers['Cache-Control'] = 'private, no-store'
    return dict(items=[assessment_view(row) for row in rows[:limit]], has_more=len(rows) > limit)


@router.post('/employees/{employee_id}/assessments', status_code=201)
async def create_assessment(employee_id: int, payload: AssessmentInput, request: Request, response: Response,
                            db: DbSession, principal: CurrentPrincipal):
    access = await authorize(db, principal, ASSESS)
    await access.require_ids(db, [employee_id])
    await authorize_save(request, db, principal, ASSESS, employee_id)
    try:
        row = await save_employee_assessment(db, employee_id=employee_id, actor_id=principal.user_id,
                                             **payload.model_dump())
    except SickLeavePayConfigError as exc:
        await db.rollback()
        raise ApiError('SICK_LEAVE_ASSESSMENT_NEEDS_REVIEW', str(exc), 409) from None
    result = assessment_view(row)
    await db.commit()
    response.headers['Cache-Control'] = 'private, no-store'
    return result
