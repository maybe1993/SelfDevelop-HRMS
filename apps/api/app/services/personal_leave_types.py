"""员工按日期核对自己的可申请假别、额度单位和可用余额。"""
from decimal import Decimal

from sqlalchemy import select

from app.models.attendance import LeaveQuota, LeaveType
from app.services.comp_credit import active_type
from app.services.comp_leave_usage import usable_at
from app.services.leave_balance_settings import HOURS_PER_DAY, display_amounts, settings
from app.services.leave_reconciliation import require_review
from app.services.leave_usage import (LeaveUsageError, eligible_by_gender, manages_quota,
                                      profile_gender, supports_personal_application)


def public_settings(kind):
    config = settings(kind)
    return {key: config[key] for key in ('balance_unit', 'balance_step', 'allow_overdraft', 'overdraft_limit')}


async def personal_comp_balance(db, employee_id, kind, day):
    minutes = await usable_at(db, employee_id, kind, day)
    config = public_settings(kind)
    factor = Decimal(60) if config['balance_unit'] == 'hour' else HOURS_PER_DAY * 60
    return {**config, 'remaining_amount': str((minutes / factor).quantize(Decimal('.000001')))}


async def available_types(db, employee_id):
    kinds = (await db.scalars(select(LeaveType).where(LeaveType.status == 'active',
        LeaveType.is_public_rest.is_(False)).order_by(LeaveType.id))).all()
    note = None
    try:
        comp = await active_type(db)
    except ValueError:
        comp = None
        note = '调休假别需要由人事核对，其他已列出的假别可以单独选择。'
    gender = await profile_gender(db, employee_id) if any(k.gender_limit != 'none' for k in kinds) else None
    return [kind for kind in kinds if supports_personal_application(kind) and eligible_by_gender(kind, gender)
            and (kind.special_kind != 'compensatory' or (comp is not None and comp.id == kind.id))], note


async def catalog(db, employee_id, day):
    kinds, note = await available_types(db, employee_id)
    quotas = {row.leave_type:row for row in (await db.scalars(select(LeaveQuota).where(
        LeaveQuota.employee_id == employee_id, LeaveQuota.year == day.year))).all()}
    previously_granted = set(await db.scalars(select(LeaveQuota.leave_type).where(
        LeaveQuota.employee_id == employee_id, LeaveQuota.year != day.year).distinct()))
    items = []
    for kind in kinds:
        item = dict(key=kind.key, name=kind.name, special_kind=kind.special_kind, **public_settings(kind))
        if kind.require_proof:
            item['require_proof'] = True
        if kind.special_kind == 'compensatory':
            try:
                item.update(await personal_comp_balance(db, employee_id, kind, day), balance_state='available')
            except LeaveUsageError:
                item.update(balance_state='review', remaining_amount=None)
        else:
            quota = quotas.get(kind.key)
            if quota is not None:
                try:
                    await require_review(db, quota)
                    item.update(remaining_amount=display_amounts(quota, kind)['remaining_amount'], balance_state='available')
                except LeaveUsageError:
                    item.update(remaining_amount=None, balance_state='review')
            elif kind.allow_overdraft:
                item.update(remaining_amount='0', balance_state='available')
            elif manages_quota(kind) or kind.key in previously_granted:
                item.update(remaining_amount=None, balance_state='not_granted')
            else:
                item.update(remaining_amount=None, balance_state='unlimited')
        items.append(item)
    return dict(on_date=day, items=items, note=note)
