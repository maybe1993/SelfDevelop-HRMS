"""同一员工和排班日期的调休按日报差额登记，不重复转入。"""
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.models.attendance import LeaveType
from app.models.comp_credit import OvertimeLeaveCredit as Credit


LEGACY_APPLICATION = '旧调休申请只有日期和小时数。请在员工中心重新选择“调休”，填写假别和起止时间。'


async def active_type(db):
    candidates = (await db.scalars(select(LeaveType).where(
        LeaveType.status == 'active', LeaveType.special_kind == 'compensatory',
        LeaveType.is_public_rest.is_(False)).order_by(LeaveType.id).limit(2))).all()
    if len(candidates) > 1:
        raise ValueError('有多项启用的调休假别，请由 HR 核对并保留一项。原余额和历史申请仍保留。')
    return candidates[0] if candidates else None


async def ensure_new_comp_type(db, public_rest):
    from app.api.auth import ApiError
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    if public_rest:
        raise ApiError('COMP_LEAVE_TYPE_CONFLICT', '调休需要提交申请，不能同时设为排班公休。', status=409)
    existing = await db.scalar(select(LeaveType.id).where(LeaveType.status == 'active',
                               LeaveType.special_kind == 'compensatory').limit(1))
    if existing:
        raise ApiError('COMP_LEAVE_TYPE_CONFLICT', '已有启用的调休假别，请核对原假别。', status=409)


def credited_minutes(basis):
    if not basis or basis.get('pay_mode', 'ot_pay') == 'ot_pay':
        return Decimal(0)
    if basis.get('pay_mode') != 'compensatory':
        raise ValueError('加班补偿方式无法确认，请核对加班规则。')
    minutes = basis.get('effective_minutes')
    try:
        ratio = Decimal(str(basis['compensatory_ratio']))
    except (KeyError, InvalidOperation, ValueError):
        raise ValueError('调休换算比例无法确认，请核对加班规则。') from None
    if (type(minutes) is not int or not 0 <= minutes <= 1440
            or not ratio.is_finite() or ratio <= 0 or ratio > 10 or ratio != ratio.quantize(Decimal('.01'))):
        raise ValueError('加班分钟或调休比例超出可办理范围，请核对日报。')
    return Decimal(minutes) * ratio


async def history(db, quota, as_of):
    from app.models.attendance import LeaveQuota
    from app.services.comp_leave_usage import lots, settle_overdraft
    kind = await db.scalar(select(LeaveType).where(LeaveType.key == quota.leave_type))
    quotas = (await db.scalars(select(LeaveQuota).where(LeaveQuota.employee_id == quota.employee_id,
        LeaveQuota.leave_type == quota.leave_type))).all()
    balances = await lots(db, quota.employee_id, kind, {q.year:q for q in quotas}) if kind else {}
    balances = settle_overdraft(balances, as_of)
    quota_id = quota.id
    events = (await db.scalars(select(Credit).where(Credit.quota_id == quota_id)
                               .order_by(Credit.work_date.desc(), Credit.id.desc()))).all()
    latest = {}
    for e in events:
        latest.setdefault(e.work_date,e.id)
    expired = {e.id: lot.minutes for e in events if latest[e.work_date] == e.id
               and (lot := balances.get(f'day:{quota_id}:{e.work_date}'))
               and lot.end is not None and lot.end < as_of and lot.minutes > 0}
    return dict(on_date=as_of, expired_unused_minutes=str(sum(expired.values(), Decimal(0))),
                items=[dict(id=e.id, work_date=e.work_date.isoformat(), changed_minutes=str(e.change_minutes),
                 expired_unused_minutes=str(expired.get(e.id,0)),
                 credited_minutes=str(e.credited_minutes), expires_on=e.expires_on, actor_id=e.actor_id, created_at=e.created_at.isoformat(),
                 rule_name=(e.overtime_basis or {}).get('name'), rule_version=(e.overtime_basis or {}).get('version'),
                 effective_minutes=(e.overtime_basis or {}).get('effective_minutes'),
                 compensatory_ratio=(e.overtime_basis or {}).get('compensatory_ratio'))
            for e in events])


def ledger_days(minutes):
    from decimal import ROUND_HALF_UP
    return (minutes / Decimal(480)).quantize(Decimal('.000001'), rounding=ROUND_HALF_UP)


async def quota_for_year(db, employee_id, kind, year):
    from app.models.attendance import LeaveQuota
    row = await db.scalar(select(LeaveQuota).where(LeaveQuota.employee_id == employee_id,
        LeaveQuota.leave_type == kind.key, LeaveQuota.year == year).with_for_update())
    if row is None:
        row = LeaveQuota(employee_id=employee_id, leave_type=kind.key, year=year,
                         granted_days=0, reserved_days=0, used_days=0, source='overtime')
        db.add(row)
        await db.flush()
    return row


async def credit_total_minutes(db, quota_ids):
    from collections import defaultdict
    from sqlalchemy import func
    from app.models.comprehensive_hours import ComprehensiveHoursSettlement as Settlement

    totals = defaultdict(Decimal)
    for model, field in ((Credit, Credit.change_minutes), (Settlement, Settlement.comp_credit_minutes)):
        quota = model.quota_id if model is Credit else model.comp_quota_id
        values = (await db.execute(select(quota, func.sum(field)).where(quota.in_(quota_ids)).group_by(quota))).all()
        for quota_id, value in values:
            totals[quota_id] += value
    return totals


async def sync_daily_credits(db, results, actor_id, *, actual_minutes=None):
    """重算已锁好员工及来源；由调用方将日报、额度和办理记录一起保存。"""
    from collections import defaultdict
    from app.models.attendance import LeaveQuota
    if not results:
        return
    ids = {person for person, day, basis in results}
    dates = [day for person, day, basis in results]
    query = select(Credit).where(Credit.employee_id.in_(ids), Credit.work_date.between(min(dates), max(dates)))
    latest = {(row.employee_id, row.work_date):row for row in
              (await db.scalars(query.order_by(Credit.id))).all()}
    from app.services.comp_expiry_policy import expiry_date
    from app.services.payroll_overtime_compensation import locked_day_compensations
    def pays(eid, day, basis):
        value = basis or {}
        return (value.get('pay_mode','ot_pay') == 'ot_pay' and
                value.get('effective_minutes', (actual_minutes or {}).get((eid, day), 0)) > 0)

    relevant = [(eid,day) for eid,day,basis in results
                if (eid,day) in latest or (basis or {}).get('pay_mode') == 'compensatory' or pays(eid,day,basis)]
    locked = await locked_day_compensations(db, relevant)
    active = None
    totals = defaultdict(Decimal)
    affected = {}
    records = []
    for employee_id, day, basis in results:
        before = latest.get((employee_id, day))
        desired = credited_minutes(basis)
        paying = pays(employee_id,day,basis)
        for proof in locked.get((employee_id,day), ()):
            locked_mode = proof['pay_mode']
            if (desired and locked_mode in ('ot_pay','unknown') or
                paying and (locked_mode == 'compensatory' or
                            locked_mode == 'unknown' and before is not None and before.credited_minutes > 0)):
                raise ValueError(f'{day} 的工资已锁定，原加班补偿与本次转入或冲回需要核对。请由 HR 办理工资调整。')
        if not desired and (before is None or before.credited_minutes == 0):
            continue
        if before and before.credited_minutes == desired and before.overtime_basis == basis:
            continue
        if desired:
            if active is None:
                active = await active_type(db)
            if active is None or active.id != basis.get('comp_leave_type_id'):
                raise ValueError('日报指定的调休假别已变化，请核对假别和加班规则后重新计算。')
            quota = await quota_for_year(db, employee_id, active, day.year)
        else:
            quota = await db.get(LeaveQuota, before.quota_id, with_for_update=True)
        if before and before.credited_minutes and before.quota_id != quota.id:
            raise ValueError('原调休已记入另一份额度，请 HR 核对两份记录后重新办理。')
        change = desired - (before.credited_minutes if before else 0)
        totals[quota.id] += change
        affected[quota.id] = quota
        expires = (before.expires_on if before and (not desired or before.quota_id == quota.id)
                   else expiry_date(active, day))
        records.append(Credit(expires_on=expires, employee_id=employee_id, work_date=day, previous_id=before.id if before else None,
                              quota_id=quota.id, credited_minutes=desired, change_minutes=change,
                              overtime_basis=basis, actor_id=actor_id))
    if not records:
        return
    previous = await credit_total_minutes(db, list(affected))
    for key, quota in affected.items():
        prior_minutes = previous.get(key, Decimal(0))
        # 先合计全部精确分钟再换算，零头保留，避免每一天单独换算导致长期累积误差。
        quota.granted_days += ledger_days(prior_minutes + totals[key]) - ledger_days(prior_minutes)
    db.add_all(records)
    await db.flush()
