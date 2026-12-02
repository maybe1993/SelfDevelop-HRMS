"""HR 在合同管理页设置提前天数，并查看发给本人的到期提醒。"""
from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.contract_reminder import ContractReminder, ContractReminderEvent, ContractReminderSetting
from app.models.hr import Contract
from app.models.system import Employee
from app.services.contract_reminders import MANAGE, READ, RECEIVE
from app.services.employee_access import employee_access

router = APIRouter(prefix='/api/v1/hr/contract-reminders', tags=['hr'])


class ReminderOptions(BaseModel):
    enabled: bool
    advance_days: int = Field(ge=1, le=180)


def require(principal, permission):
    if permission == RECEIVE and permission not in principal.permission_codes:
        raise Forbidden(RECEIVE, '你的角色尚未被指定为合同到期提醒收件人')
    for code in (READ, permission):
        if not principal.has_permission(code):
            raise Forbidden(code)


@router.get('/settings')
async def settings(db: DbSession, principal: CurrentPrincipal):
    require(principal, MANAGE)
    row = await db.get(ContractReminderSetting, 1)
    return {'enabled': bool(row and row.enabled), 'advance_days': row.advance_days if row else 30}


@router.put('/settings')
async def save(options: ReminderOptions, request: Request, db: DbSession, principal: CurrentPrincipal):
    require(principal, MANAGE)
    values = options.model_dump()
    stmt = insert(ContractReminderSetting).values(id=1, **values)
    await db.execute(stmt.on_conflict_do_update(index_elements=['id'], set_={**values, 'last_checked_on': None},
        where=or_(ContractReminderSetting.enabled != options.enabled,
                  ContractReminderSetting.advance_days != options.advance_days)))
    await current_login(request, db, lock=True)
    return values


@router.get('')
async def inbox(db: DbSession, principal: CurrentPrincipal, page: int = Query(1, ge=1, le=2147483647),
                page_size: int = Query(20, ge=1, le=100)):
    require(principal, RECEIVE)
    access = await employee_access(db, principal)
    stmt = (select(ContractReminder, ContractReminderEvent, Contract.contract_no, Employee.name)
            .join(ContractReminderEvent, ContractReminderEvent.contract_id == ContractReminder.contract_id)
            .join(Contract, Contract.id == ContractReminder.contract_id).join(Employee, Employee.id == Contract.employee_id)
            .where(ContractReminder.user_id == principal.user_id, access.predicate()))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = await db.execute(stmt.order_by(ContractReminderEvent.sent_on.desc(), Contract.id.desc())
                            .offset((page-1)*page_size).limit(page_size))
    return {'total': total, 'items': [
        {'contract_id': receipt.contract_id, 'contract_no': number, 'employee_name': name,
         'end_date': event.end_date, 'sent_on': event.sent_on, 'read': receipt.read_at is not None}
        for receipt, event, number, name in rows]}


@router.post('/{contract_id}/read')
async def mark_read(contract_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    require(principal, RECEIVE)
    row = await db.scalar(select(ContractReminder).where(ContractReminder.contract_id == contract_id,
        ContractReminder.user_id == principal.user_id).with_for_update())
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    if row is None or not await db.scalar(select(Contract.id).where(Contract.id == contract_id,
                                                   Contract.employee_id.in_(access.employee_ids()))):
        raise NotFound('这条提醒不存在或已不在你的负责范围内')
    if row.read_at is None:
        row.read_at = datetime.now(timezone.utc)
    return {'read': True}
