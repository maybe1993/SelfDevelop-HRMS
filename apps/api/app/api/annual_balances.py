"""离职待扣款核定：原工资保留，新记录用于核对后续待扣余额。"""
import hashlib
import hmac
from decimal import Decimal
from typing import Literal
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from app.services.payroll_employment import last_pay_day, explicit_pay_end
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.core.login_access import current_login
from app.models.annual_payment import AnnualBalanceEvent
from app.models.hr import LifecycleEvent
from app.models.payroll import PayrollDetail
from app.services.annual_balance_review import append_event, revision, amount
from app.services.annual_balance_store import values
from app.services.annual_payment_ledger import history, signed, checked_period
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.field_visibility import field_mode, require_visible

router=APIRouter(prefix='/api/v1/payroll/annual-balances',tags=['payroll'])


class ReviewCreate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_configuration_token: str=Field(pattern=r'^[0-9a-f]{64}$')
    request_key: str=Field(min_length=1,max_length=128)
    source_id: str=Field(min_length=1,max_length=128)
    prior_period: str | None = Field(default=None, pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    action: Literal['recover','waive','receipt']
    amount: str=Field(min_length=1,max_length=32)
    reason: str=Field(min_length=1,max_length=500)
    reference: str=Field(default='',max_length=200)
    effective_period: str=Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')


async def state_for(db,employee,prior_period=None):
    last_pay_day(employee)  # 日期不完整时沿原待核对提示返回，不继续采用余额。
    ledger=await history(db,employee.id,datetime.now(ZoneInfo('Asia/Shanghai')).year)
    archives = {old['rows'][-1].period: old for old in ledger.get('balance_archives', ledger['prior_terms'])}
    if prior_period is not None:
        if prior_period not in archives:
            raise AnnualPaymentError('找不到这段任职的工资，请重新选择原任期。')
        ledger = archives[prior_period]
        exit_row = await db.scalar(select(LifecycleEvent).where(
            LifecycleEvent.employee_id == employee.id, LifecycleEvent.action == 'resign',
            LifecycleEvent.id > ledger['start_event'], LifecycleEvent.id < ledger['end_event']
        ).order_by(LifecycleEvent.id.desc()).limit(1))
        ledger['closed_before_rehire'] = bool(exit_row and exit_row.effective_date < ledger['next_hire']
            and prior_period >= (exit_row.last_pay_date or exit_row.effective_date).strftime('%Y-%m'))
    ledger['prior_periods'] = sorted(archives, reverse=True)
    rows=ledger['rows'];anchor=rows[-1] if rows else None
    events=list((await db.scalars(select(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id==employee.id)
        .order_by(AnnualBalanceEvent.version))).all())
    state=ledger['balance_state']
    if anchor and state is None:
        raise AnnualPaymentError('原工资没有可核对的待扣明细，请先核对原工资')
    token=signed(dict(employee_id=employee.id,status=employee.status,leave=str(employee.leave_date),
        **({'prior_period':prior_period, 'end_event':ledger['end_event']} if prior_period else {}),
        **({'last_pay_date':str(employee.last_pay_date)} if explicit_pay_end(employee) else {}),original=ledger['previous'],events=ledger['review_events'],state=state))
    return ledger,anchor,events,state,token


def can_review(ledger, employee, anchor):
    if 'end_event' in ledger:
        return ledger['closed_before_rehire']
    return bool(employee.status == 'left' and employee.leave_date and anchor
                and anchor.period >= last_pay_day(employee).strftime('%Y-%m'))


@router.get('/{employee_id}')
async def read(employee_id:int,request:Request,db:DbSession,principal:CurrentPrincipal,prior_period:str | None=None):
    if not principal.has_permission('payroll:read'):raise Forbidden('payroll:read')
    access=await employee_access(db,principal);await access.employee(db,employee_id)
    await lock_employees(db,[employee_id],no_key=True)
    await current_login(request,db,lock=True)
    access=await employee_access(db,principal);employee=await access.employee(db,employee_id);await db.refresh(employee)
    if prior_period is not None:
        require_visible(principal,'payroll:view_amount','payroll')
    try:ledger,anchor,events,state,token=await state_for(db,employee,prior_period)
    except (AnnualPaymentError,ValueError,KeyError,TypeError):
        raise ApiError('ANNUAL_BALANCE_REVIEW_REQUIRED','原工资或核定记录无法完整核对，请联系HR检查',409) from None
    visible=field_mode(principal,'payroll:view_amount','payroll')=='visible'
    included = {row['id'] for row in ledger['review_events']}
    events = [e for e in events if e.id in included]
    return dict(employee_id=employee_id,configuration_token=token,amounts_hidden=not visible,
        original_period=anchor.period if anchor else None,
        prior_period=prior_period, prior_periods=ledger['prior_periods'] if visible else [],
        can_review=bool(visible and principal.has_permission('payroll:adjust') and can_review(ledger,employee,anchor)),
        state=state if visible else None,
        events=[dict(e.event,event_id=e.id,effective_period=e.effective_period) for e in events] if visible else [],
        message='核定收回不等于已经收款。登记实际归还前请核对归还凭据；原工资和缴费记录保留。')


@router.post('/{employee_id}',status_code=201)
async def create(employee_id:int,payload:ReviewCreate,request:Request,db:DbSession,principal:CurrentPrincipal):
    if not principal.has_permission('payroll:adjust'):raise Forbidden('payroll:adjust')
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal,'payroll:view_amount','payroll')
    access=await employee_access(db,principal);await access.employee(db,employee_id)
    await lock_employees(db,[employee_id],no_key=True)
    await current_login(request,db,lock=True)
    access=await employee_access(db,principal);employee=await access.employee(db,employee_id);await db.refresh(employee)
    try:
        checked_period(payload.effective_period)
        event=dict(id=payload.request_key,source_id=payload.source_id,action=payload.action,
            amount=format(amount(payload.amount),'.2f'),reason=payload.reason.strip(),reference=payload.reference.strip())
        if event['reason']=='***' or event['reference']=='***':raise AnnualPaymentError('不能使用隐藏内容核定，请重新核对')
        ledger,anchor,events,state,token=await state_for(db,employee,payload.prior_period)
        existing=next((e for e in events if e.request_key==payload.request_key),None)
        if existing:
            if (existing.event!=event or existing.effective_period!=payload.effective_period
                    or existing.id not in {row['id'] for row in ledger['review_events']}):
                raise AnnualPaymentError('这次处理编号已采用，不能改成其他内容')
            return dict(id=existing.id,idempotent=True,message='这次处理已保存，本次没有重复减少余额。')
        if not hmac.compare_digest(token,payload.expected_configuration_token):
            raise AnnualPaymentError('待扣款来源或余额已经变化，请重新读取核对')
        if not can_review(ledger, employee, anchor):
            raise AnnualPaymentError('请先完成最后计薪月份的工资锁定，再核定剩余待扣款')
        if payload.effective_period<=anchor.period or (ledger['review_not_before'] and payload.effective_period<ledger['review_not_before']):
            raise AnnualPaymentError('处理月份须晚于原锁定工资，不早于已有核定月份')
        locked=await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id==employee_id,
            PayrollDetail.period>=payload.effective_period,PayrollDetail.status.in_(['locked','adjusted'])).limit(1))
        if locked and payload.prior_period is None:raise AnnualPaymentError('处理月份或以后已有锁定工资，请选择尚未锁定的月份')
        after=append_event(state,event,expected_revision=revision(state))
        receipt_key=hashlib.sha256(event['reference'].encode()).hexdigest() if event['action']=='receipt' else None
        if receipt_key:
            from app.services.annual_recovery_store import ensure_new_receipt
            await ensure_new_receipt(db,employee_id,event['reference'])
        row=AnnualBalanceEvent(employee_id=employee_id,anchor_id=anchor.id,version=len(events)+1,
            request_key=event['id'],receipt_key=receipt_key,effective_period=payload.effective_period,
            event=after['events'][-1],created_by=principal.user_id)
        row.digest=signed(values(row));db.add(row)
        await db.commit();await db.refresh(row)
        if payload.prior_period:
            return dict(id=row.id,idempotent=False,message='原任期核定已保存。本次处理不会改动工资，也不会带入返聘工资。')
        return dict(id=row.id,idempotent=False,message='核定记录已保存，原工资保留。后续试算会重新核对待扣余额。')
    except AnnualPaymentError as exc:
        raise ApiError('ANNUAL_BALANCE_CHANGED',str(exc),409) from None
