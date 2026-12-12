"""年度多发款核定和工资外归还；角色配置控制读写、金额及人员范围。"""
import hmac
from typing import Literal
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.annual_recovery import AnnualRecoveryRegistration, AnnualRecoveryEvent
from app.services.annual_payment_ledger import signed
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_recovery_core import register, revision, money, _period, _text
from app.services.annual_recovery_store import (state_for, books_for, registration_values, event_values,
    ensure_unlocked, ensure_new_receipt, source_revision_for)
from app.services.annual_recovery_recheck import append_event, normalize_event, effective_registration
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode, require_visible

router = APIRouter(prefix='/api/v1/payroll/annual-recoveries', tags=['payroll'])


class RegistrationCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_configuration_token: str = Field(pattern=r'^[0-9a-f]{64}$')
    request_key: str = Field(min_length=1, max_length=128)
    source_id: str = Field(min_length=1, max_length=128)
    receivable_amount: str = Field(min_length=1, max_length=32)
    effective_period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    reason: str = Field(min_length=1, max_length=500)
    verification_basis: str = Field(min_length=1, max_length=500)


class EventCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_configuration_token: str = Field(pattern=r'^[0-9a-f]{64}$')
    request_key: str = Field(min_length=1, max_length=128)
    action: Literal['receipt', 'cancel', 'prior_refund']
    prior_period: str | None = Field(default=None, pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    amount: str = Field(min_length=1, max_length=32)
    effective_period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    reason: str = Field(min_length=1, max_length=500)
    reference: str = Field(default='', max_length=200)


async def employee_for(db, principal, request, employee_id):
    access = await employee_access(db, principal); await access.employee(db, employee_id)
    await lock_employees(db, [employee_id], no_key=True)
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal); employee = await access.employee(db, employee_id)
    await db.refresh(employee)
    return employee


def changed(message):
    return ApiError('ANNUAL_RECOVERY_CHANGED', message, 409)


@router.get('/{employee_id}')
async def read(employee_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
               year: int = Query(ge=1900, le=9998)):
    if not principal.has_permission('payroll:read'): raise Forbidden('payroll:read')
    employee = await employee_for(db, principal, request, employee_id)
    try: value = await state_for(db, employee, year)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise changed('原年度款或收回历史无法完整核对，请联系HR检查') from None
    visible = field_mode(principal, 'payroll:view_amount', 'payroll')=='visible'
    active = {row['state']['registration']['source_id'] for row in value['books'] if row['state']['status']!='cancelled'}
    choices = [dict(row, already_registered=row['source_id'] in active) for row in value['candidates']]
    books = []
    for row in value['books']:
        entry = effective_registration(row['state'])
        if entry['year'] != year:
            continue
        prior = value['prior'].get(entry['source_id'])
        books.append(dict(row, prior_period=prior,
            source_changed=not prior and entry['source_revision'] != source_revision_for(value, row['state']),
            recheck_basis=None if prior else next((c for c in value['source_bases'] if c['source_id']==entry['source_id']),None)))
    return dict(employee_id=employee_id, year=year, configuration_token=value['configuration_token'],
        amounts_hidden=not visible, can_manage=visible and principal.has_permission('payroll:adjust'),
        candidates=choices if visible else [], books=books if visible else [],
        latest_locked=value['latest_locked'], payroll_integration=True,
        message='核定需收回不等于已经归还。请分别核对税款和个人缴费，原工资保留。')


@router.post('/{employee_id}', status_code=201)
async def create(employee_id: int, payload: RegistrationCreate, request: Request, db: DbSession,
                 principal: CurrentPrincipal, year: int = Query(ge=1900, le=9998)):
    if not principal.has_permission('payroll:adjust'): raise Forbidden('payroll:adjust')
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    employee = await employee_for(db, principal, request, employee_id)
    try:
        key = _text(payload.request_key, '登记编号', 128)
        if key.startswith('payroll:'):raise AnnualPaymentError('该处理编号由工资采用记录专用，请重新读取')
        normalized = dict(source_id=_text(payload.source_id, '原工资来源', 128),
            receivable_amount=format(money(payload.receivable_amount, '核定需收回金额'), '.2f'),
            effective_period=_period(payload.effective_period), reason=_text(payload.reason, '登记原因', 500),
            verification_basis=_text(payload.verification_basis, '金额核对依据', 500))
        rows, events, books = await books_for(db, employee_id)
        existing = next((row for row in rows if row.request_key==key), None)
        if existing:
            if existing.year!=year or any(existing.registration[k]!=v for k,v in normalized.items()):
                raise AnnualPaymentError('登记编号已经采用，不能改成另一笔内容')
            return dict(id=existing.id, idempotent=True, message='这份核定已经保存，本次没有重复登记。')
        if any(e.request_key==key for e in events):
            raise AnnualPaymentError('处理编号已经用于收回历史，请重新读取')
        value = await state_for(db, employee, year)
        if not hmac.compare_digest(value['configuration_token'], payload.expected_configuration_token):
            raise AnnualPaymentError('原工资、任职或收回记录已经变化，请重新读取核对')
        choice = next((r for r in value['candidates'] if r['source_id']==normalized['source_id']), None)
        if choice is None: raise AnnualPaymentError('所选原月份没有可核对的年度多发款，请重新读取')
        if any(r['state']['status']!='cancelled' and r['state']['registration']['source_id']==choice['source_id'] for r in books):
            raise AnnualPaymentError('这笔原年度款已有收回登记，请核对原记录，不能重复登记')
        await ensure_unlocked(db, employee_id, normalized['effective_period'])
        state = register(choice, expected_source_revision=choice['source_revision'],
            locked_through=value['protected_through'], request_key=key,
            **{k:v for k,v in normalized.items() if k!='source_id'})
        row = AnnualRecoveryRegistration(employee_id=employee_id, year=year, version=len(rows)+1,
            request_key=key, source_id=choice['source_id'], registration=state['registration'], created_by=principal.user_id)
        row.digest = signed(registration_values(row)); db.add(row)
        await db.commit(); await db.refresh(row)
        return dict(id=row.id, idempotent=False, message='年度需收回金额已登记，原工资保留。')
    except AnnualPaymentError as exc: raise changed(str(exc)) from None


@router.post('/{employee_id}/{registration_id}/events', status_code=201)
async def create_event(employee_id: int, registration_id: int, payload: EventCreate, request: Request,
                       db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('payroll:adjust'): raise Forbidden('payroll:adjust')
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    employee = await employee_for(db, principal, request, employee_id)
    try:
        event = normalize_event(dict(id=payload.request_key, action=payload.action, amount=payload.amount,
            period=payload.effective_period, reason=payload.reason, reference=payload.reference), {})
        if event['id'].startswith('payroll:'):raise AnnualPaymentError('该处理编号由工资采用记录专用，请重新读取')
        rows, events, books = await books_for(db, employee_id)
        row = next((r for r in rows if r.id==registration_id), None)
        if row is None: raise NotFound()
        value = await state_for(db, employee, row.year)
        prior = value['prior'].get(row.source_id)
        if prior != payload.prior_period:
            raise AnnualPaymentError('任职记录已变化，请重新选择对应任期后办理。')
        if prior and event['action'] == 'cancel':
            raise AnnualPaymentError('原任期只登记实际收退款，不能在返聘后作废原登记。')
        if not prior and event['action'] == 'prior_refund':
            raise AnnualPaymentError('本次任职的退款应在工资中办理，请重新核对。')
        previous = next((r for r in events if r.request_key==event['id']), None)
        if previous:
            if previous.registration_id!=row.id or previous.event!=event:
                raise AnnualPaymentError('处理编号已经采用，不能改成另一笔内容')
            return dict(id=previous.id, idempotent=True, message='这次处理已经保存，本次没有重复收回。')
        if any(r.request_key==event['id'] for r in rows):
            raise AnnualPaymentError('处理编号已经用于核定登记，请重新读取')
        if not hmac.compare_digest(value['configuration_token'], payload.expected_configuration_token):
            raise AnnualPaymentError('原工资、任职或收回余额已经变化，请重新读取核对')
        if not prior:
            await ensure_unlocked(db, employee_id, event['period'])
        state = next(r['state'] for r in books if r['record_id']==row.id)
        # 已核定的原任期款项只登记实际收付，不能按新任期工资重新推算。
        source = effective_registration(state)['source_revision'] if prior else source_revision_for(value, state)
        after = append_event(state, event, expected_revision=revision(state), current_source_revision=source)
        receipt = await ensure_new_receipt(db, employee_id, event['reference']) if event['action'] in ('receipt','prior_refund') else None
        saved = AnnualRecoveryEvent(employee_id=employee_id, registration_id=row.id, version=after['version'],
            request_key=event['id'], receipt_key=receipt, event=after['events'][-1], created_by=principal.user_id)
        saved.digest = signed(event_values(saved)); db.add(saved)
        await db.commit(); await db.refresh(saved)
        return dict(id=saved.id, idempotent=False, message='处理记录已保存，原工资、税款和缴费保留。')
    except AnnualPaymentError as exc: raise changed(str(exc)) from None


class RecheckCreate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_configuration_token: str=Field(pattern=r'^[0-9a-f]{64}$')
    request_key: str=Field(min_length=1,max_length=128)
    receivable_amount: str=Field(min_length=1,max_length=32)
    effective_period: str=Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    reason: str=Field(min_length=1,max_length=500)
    verification_basis: str=Field(min_length=1,max_length=500)


@router.post('/{employee_id}/{registration_id}/recheck',status_code=201)
async def recheck(employee_id:int,registration_id:int,payload:RecheckCreate,request:Request,
                  db:DbSession,principal:CurrentPrincipal):
    if not principal.has_permission('payroll:adjust'):raise Forbidden('payroll:adjust')
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal,'payroll:view_amount','payroll')
    employee=await employee_for(db,principal,request,employee_id)
    try:
        key=_text(payload.request_key,'重新核对编号',128)
        if key.startswith('payroll:'):raise AnnualPaymentError('该处理编号由工资采用记录专用，请重新读取')
        normalized=dict(id=key,action='recheck',amount=format(money(payload.receivable_amount,'重新核定需收回金额'),'.2f'),
            period=_period(payload.effective_period),reason=_text(payload.reason,'重新核对原因',500),
            reference=_text(payload.verification_basis,'税款及个人缴费核对依据',500))
        rows,events,books=await books_for(db,employee_id)
        row=next((r for r in rows if r.id==registration_id),None)
        if row is None:raise NotFound()
        previous=next((e for e in events if e.request_key==key),None)
        if previous:
            if previous.registration_id!=row.id or any(previous.event.get(k)!=v for k,v in normalized.items()):
                raise AnnualPaymentError('重新核对编号已经采用，不能改成另一笔内容')
            return dict(id=previous.id,idempotent=True,message='这次重新核对已经保存，本次没有重复处理。')
        if any(r.request_key==key for r in rows):raise AnnualPaymentError('处理编号已经用于原核定登记，请重新读取')
        value=await state_for(db,employee,row.year)
        if not hmac.compare_digest(value['configuration_token'],payload.expected_configuration_token):
            raise AnnualPaymentError('原工资、任职或收退款记录已经变化，请重新读取核对')
        if row.source_id in value['prior']:
            raise AnnualPaymentError('原任期登记请按原核定金额单独办理收退款。')
        await ensure_unlocked(db,employee_id,normalized['period'])
        current=next((c for c in value['source_bases'] if c['source_id']==row.source_id),None)
        if current is None:raise AnnualPaymentError('原月份工资来源已缺失，请先核对原工资')
        state=next(b['state'] for b in books if b['record_id']==row.id)
        event=normalize_event(dict(normalized,basis=current,locked_through=value['protected_through']),state['registration'])
        after=append_event(state,event,expected_revision=revision(state),current_source_revision=current['source_revision'])
        saved=AnnualRecoveryEvent(employee_id=employee_id,registration_id=row.id,version=after['version'],
            request_key=key,receipt_key=None,event=after['events'][-1],created_by=principal.user_id)
        saved.digest=signed(event_values(saved));db.add(saved)
        await db.commit();await db.refresh(saved)
        return dict(id=saved.id,idempotent=False,message='重新核对已保存。原收款保留，待收及待退金额已分别更新。')
    except AnnualPaymentError as exc:raise changed(str(exc)) from None
