"""HR 办理人按月参保，员工只查本人。"""
from decimal import Decimal
import hashlib
import hmac
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.config import get_settings
from app.core.login_access import current_login
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.insurance_change import InsuranceMonthlyChange as Change, InsuranceMonthlyComponent as Component
from app.services.attendance_freshness import lock_employees, lock_sources
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode, require_visible
from app.services.insurance import InsuranceConfigError
from app.services.insurance_coverage import coverage_data, month_end

router = APIRouter(prefix='/api/v1', tags=['insurance'])


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    component: Literal['si','hf']
    status: Literal['active','stopped']
    policy_id: int | None = Field(default=None, gt=0, strict=True)
    declared_base: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)

    @model_validator(mode='after')
    def check_selection(self):
        if self.status == 'active' and (self.policy_id is None or self.declared_base is None):
            raise ValueError('继续缴费或新参保时请选择政策并填写申报基数。')
        if self.status == 'stopped' and (self.policy_id is not None or self.declared_base is not None):
            raise ValueError('已选择停缴，无需再填政策和基数。')
        return self


class MonthlyChange(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    employee_id: int = Field(gt=0, strict=True)
    effective_month: str
    request_id: UUID
    expected_configuration_token: str = Field(pattern=r'^[0-9a-f]{64}$')
    reason: str = Field(min_length=1, max_length=500)
    components: list[Selection] = Field(min_length=1,max_length=2)

    @model_validator(mode='after')
    def unique_groups(self):
        if len({v.component for v in self.components}) != len(self.components):
            raise ValueError('社保和公积金分别只选一次。')
        return self


def check_month(period):
    try:
        return month_end(period)
    except InsuranceConfigError as exc:
        raise ApiError('INSURANCE_MONTH_INVALID', exc.message, 422) from None


async def records(db, eid):
    return (await db.execute(select(Change, Component).join(Component, Component.change_id==Change.id)
        .where(Change.employee_id==eid).order_by(Change.effective_month.desc(), Change.id.desc(), Component.component))).all()


async def token(db, eid, period, rows):
    # 资料变动后，先让办理人重新阅读员工记录及可选政策，再处理原表单。
    sources = (await db.execute(select(EmployeeInsurance.id, EmployeeInsurance.updated_at).where(
        EmployeeInsurance.employee_id==eid).order_by(EmployeeInsurance.id))).all()
    policies = (await db.execute(select(SiPolicy.id, SiPolicy.updated_at).order_by(SiPolicy.id))).all()
    rates = (await db.execute(select(SiPolicyRate.id, SiPolicyRate.updated_at).order_by(SiPolicyRate.id))).all()
    values = [eid,period,sorted({r.id for r,c in rows}),*[[(i,str(t)) for i,t in items] for items in (sources,policies,rates)]]
    return hmac.new(get_settings().SECRET_KEY.encode(),json.dumps(values,separators=(',',':')).encode(),hashlib.sha256).hexdigest()


def visible_coverage(groups, show_base):
    output = {}
    for key, group in groups.items():
        row = {k:group[k] for k in ('status','policy_name','policy_id','change_id')}
        if group.get('problem'):
            row['review_message'] = group['problem']
        if show_base:
            row.update(declared_base=group['declared_base'],base_used=group['base_used'])
        output[key] = row
    return output


@router.get('/insurance/monthly-changes')
async def read_changes(employee_id:int, effective_month:str, db:DbSession, principal:CurrentPrincipal):
    if not principal.has_permission('insurance:read'):
        raise Forbidden('insurance:read')
    await (await employee_access(db,principal)).employee(db,employee_id)
    end = check_month(effective_month)
    show_base = field_mode(principal,'insurance:view_base','insurance') == 'visible'
    rows = await records(db,employee_id)
    lookup = {p.id:p.name for p in (await db.scalars(select(SiPolicy))).all()}
    history = {}
    for r,c in rows:
        item = history.setdefault(r.id, dict(id=r.id,effective_month=r.effective_month,
            reason=r.reason if show_base else '***', created_at=r.created_at.isoformat(),components=[]))
        item['components'].append(dict(component=c.component,status=c.status,policy_id=c.policy_id,
            policy_name=lookup.get(c.policy_id),declared_base=str(c.declared_base) if show_base and c.declared_base is not None
            else '***' if c.declared_base is not None else None))
    groups = (await coverage_data(db,[employee_id],end))[employee_id]
    return dict(employee_id=employee_id,effective_month=effective_month,configuration_token=await token(db,employee_id,effective_month,rows),
                coverage=visible_coverage(groups,show_base), items=list(history.values()))


@router.post('/insurance/monthly-changes', status_code=201)
async def save_change(body:MonthlyChange, request:Request, db:DbSession, principal:CurrentPrincipal):
    if not principal.has_permission('insurance:write'):
        raise Forbidden('insurance:write')
    require_visible(principal,'insurance:view_base','insurance')
    end = check_month(body.effective_month)
    access = await employee_access(db,principal)
    await access.employee(db,body.employee_id)
    await lock_sources(db)
    await lock_employees(db,[body.employee_id],no_key=True)
    policy_ids = {v.policy_id for v in body.components if v.policy_id is not None}
    policies = {p.id:p for p in (await db.scalars(select(SiPolicy).where(SiPolicy.id.in_(policy_ids))
        .order_by(SiPolicy.id).with_for_update(read=True).execution_options(populate_existing=True))).all()}
    await current_login(request,db,lock=True)
    require_visible(principal,'insurance:view_base','insurance')
    await (await employee_access(db,principal)).employee(db,body.employee_id)
    rows = await records(db,body.employee_id)
    repeats = [(r,c) for r,c in rows if r.request_id == str(body.request_id)]
    if repeats:
        old = repeats[0][0]
        saved = {(c.component,c.status,c.policy_id,c.declared_base) for r,c in repeats}
        wanted = {(c.component,c.status,c.policy_id,c.declared_base) for c in body.components}
        if old.effective_month != body.effective_month or old.reason != body.reason or old.actor_id != principal.user_id or saved!=wanted:
            raise ApiError('INSURANCE_CHANGE_DUPLICATE','这次办理已登记，但内容不同。请刷新后核对。',409)
        return dict(id=old.id,idempotent=True,message='已登记过这次办理，可查看原记录。')
    if not hmac.compare_digest(body.expected_configuration_token, await token(db,body.employee_id,body.effective_month,rows)):
        raise ApiError('INSURANCE_CHANGE_STALE','参保记录或政策已变化，请刷新页面，核对后再办理。',409)
    for pid in policy_ids:
        policy = policies.get(pid)
        if policy is None or policy.status!='active' or policy.effective_from>end:
            raise NotFound('所选政策在这个月份无法使用，请核对生效月份与政策。')
    change = Change(employee_id=body.employee_id,effective_month=body.effective_month,reason=body.reason,
                    actor_id=principal.user_id,request_id=str(body.request_id))
    db.add(change)
    await db.flush()
    for part in body.components:
        db.add(Component(change_id=change.id,**part.model_dump()))
    await db.commit()
    return dict(id=change.id,idempotent=False,message='参保变更已按所选月份登记。已锁定的工资如需更正，请另办工资调整。')


@router.get('/my/insurance-coverage')
async def own_coverage(effective_month:str, db:DbSession, principal:CurrentPrincipal):
    from app.api.employee import _require_employee
    employee = await _require_employee(db,principal)
    groups = (await coverage_data(db,[employee.id],check_month(effective_month)))[employee.id]
    show = field_mode(principal,'insurance:view_base','insurance')=='visible'
    view = visible_coverage(groups,show)
    for row in view.values():
        row.pop('change_id')
        row.pop('policy_id')
    return dict(effective_month=effective_month,coverage=view,si_employee=groups['si']['employee'],hf_employee=groups['hf']['employee'])
