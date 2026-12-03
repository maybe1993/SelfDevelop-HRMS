"""按可用日期和到期先后占用调休。预占和释放沿用原请假使用记录。"""
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from sqlalchemy import select

from app.models.attendance import LeaveQuota, LeaveUsage
from app.models.comp_credit import OvertimeLeaveCredit as Credit
from app.models.comprehensive_hours import ComprehensiveHoursSettlement
from app.services.comp_credit import ledger_days, quota_for_year


@dataclass
class Lot:
    year: int
    start: date
    end: date | None
    minutes: Decimal


def daily_minutes(calc):
    from app.services.leave_usage import LeaveUsageError
    start, end = calc['interval']
    parts = []
    if calc['mode'] == 'natural_day':
        parts.append((start, end))
    else:
        for day, segments in calc['basis']:
            midnight = date.fromisoformat(day).toordinal() * 1440
            parts.extend((max(start, midnight+a), min(end, midnight+b)) for a,b in segments)
    days = defaultdict(int)
    for a,b in parts:
        while a < b:
            number = a // 1440
            stop = min((number+1) * 1440, b)
            days[date.fromordinal(number)] += stop-a
            a = stop
    if sum(days.values()) != calc['minutes']:
        raise LeaveUsageError('调休时段与排班无法核对，请检查排班后再提交。')
    return days


async def lots(db, employee_id, kind, quotas):
    events = (await db.scalars(select(Credit).where(Credit.employee_id == employee_id,
        Credit.quota_id.in_([q.id for q in quotas.values()])).order_by(Credit.id))).all()
    usage_rows = (await db.scalars(select(LeaveUsage).where(LeaveUsage.employee_id == employee_id,
        LeaveUsage.leave_type == kind.key, LeaveUsage.state.in_(('reserved', 'used'))))).all()
    adjustments = await settlement_adjustments(db, [employee_id])
    return make_book(quotas, events, usage_rows, [row for row in adjustments if row.comp_type == kind.key])


async def settlement_adjustments(db, employee_ids):
    return (await db.scalars(select(ComprehensiveHoursSettlement).where(
        ComprehensiveHoursSettlement.employee_id.in_(employee_ids),
        ComprehensiveHoursSettlement.comp_type.is_not(None)))).all()


def make_book(quotas, events, usage_rows, adjustments=()):
    dates = {(row.quota_id, row.work_date): row for row in events}
    book = {}
    exact_in = defaultdict(Decimal)
    quota_years = {row.id: year for year,row in quotas.items()}
    for (qid, day), row in dates.items():
        year = quota_years[qid]
        exact_in[year] += row.credited_minutes
        book[f'day:{qid}:{day}'] = Lot(year, day, row.expires_on, row.credited_minutes)

    for adjustment in adjustments:
        if adjustment.comp_credit_minutes > 0:
            year = quota_years[adjustment.comp_quota_id]
            exact_in[year] += adjustment.comp_credit_minutes
            book[f'comprehensive:{adjustment.id}'] = Lot(year,
                date.fromisoformat(adjustment.sources['comp_date']), adjustment.comp_expires_on,
                Decimal(adjustment.comp_credit_minutes))

    managed_days = defaultdict(Decimal)
    held = defaultdict(Decimal)
    calculations = [usage.calculation for usage in usage_rows]
    calculations.extend(row.comp_allocations for row in adjustments if row.comp_allocations)
    for calculation in calculations:
        allocations = calculation.get('comp_sources')
        if allocations is None:
            continue
        for key, amount in allocations.items():
            held[key] += Decimal(amount)
        for year, days in calculation['managed'].items():
            managed_days[int(year)] += Decimal(days)
    for year,q in quotas.items():
        historical_used = q.used_days + q.reserved_days - managed_days[year]
        legacy = (q.granted_days - ledger_days(exact_in[year]) - historical_used) * 480
        book[f'old:{year}'] = Lot(year, date(year,1,1), None, legacy)
        book[f'advance:{year}'] = Lot(year, date(year,1,1), None, Decimal(0))
    for key, minutes in held.items():
        if key.startswith('advance:') and key not in book:
            _, year, day = key.split(':')
            if int(year) in quotas:
                book[key] = Lot(int(year), date.fromisoformat(day), None, Decimal(0))
        if key not in book:
            from app.services.leave_usage import LeaveUsageError
            raise LeaveUsageError('原调休占用找不到对应额度，请联系 HR 核对。')
        book[key].minutes -= minutes
    return book


def settle_overdraft(book, day):
    """用已到账的额度偿还过去的透支；曾用于偿还的分钟不能在到期时再扣一次。"""
    settled = {key:replace(lot) for key,lot in book.items()}
    owed = sorted((lot for lot in settled.values() if lot.start <= day and lot.minutes < 0),
                  key=lambda lot:lot.start)
    earned = sorted((lot for lot in settled.values() if lot.start <= day and lot.minutes > 0),
                    key=lambda lot:(lot.end or date.max, lot.start))
    for debt in owed:
        for source in earned:
            if source.end is not None and source.end < debt.start:
                continue
            covered = min(source.minutes, -debt.minutes)
            source.minutes -= covered
            debt.minutes += covered
            if debt.minutes == 0:
                break
    return settled


def eligible(book, day):
    return sorted(((key, lot) for key,lot in book.items()
                   if lot.start <= day and (lot.end is None or lot.end >= day or lot.minutes < 0)),
                  key=lambda pair: (pair[1].end or date.max, pair[1].start, pair[0]))


def overdraft_minutes(kind):
    from app.services.leave_balance_settings import overdraft_days
    return overdraft_days(kind) * 480


async def usable_at(db, employee_id, kind, day):
    rows = (await db.scalars(select(LeaveQuota).where(LeaveQuota.employee_id == employee_id,
        LeaveQuota.leave_type == kind.key))).all()
    book = await lots(db, employee_id, kind, {q.year:q for q in rows})
    return sum((lot.minutes for key,lot in eligible(settle_overdraft(book, day), day)), Decimal(0))


async def annual_views(db, rows, kinds, day):
    """名单只查三次，按来源年度展示，同一员工的跨年预占按实际来源扣回。"""
    from sqlalchemy import tuple_
    from app.services.leave_balance_settings import settings
    from app.services.leave_usage import LeaveUsageError
    pairs = {(q.employee_id, q.leave_type) for q in rows
             if q.leave_type in kinds and kinds[q.leave_type].special_kind == 'compensatory'}
    if not pairs:
        return {}
    quotas = (await db.scalars(select(LeaveQuota).where(
        tuple_(LeaveQuota.employee_id, LeaveQuota.leave_type).in_(pairs)))).all()
    owners = {q.id:(q.employee_id,q.leave_type) for q in quotas}
    events = (await db.scalars(select(Credit).where(Credit.quota_id.in_(owners)).order_by(Credit.id))).all()
    uses = (await db.scalars(select(LeaveUsage).where(LeaveUsage.state.in_(('used','reserved')),
        tuple_(LeaveUsage.employee_id, LeaveUsage.leave_type).in_(pairs)))).all()
    adjustments = await settlement_adjustments(db, {employee_id for employee_id, _ in pairs})
    accounts, credit_rows, held, changes = defaultdict(dict), defaultdict(list), defaultdict(list), defaultdict(list)
    for q in quotas:
        accounts[owners[q.id]][q.year] = q
    for event in events:
        credit_rows[owners[event.quota_id]].append(event)
    for use in uses:
        held[use.employee_id,use.leave_type].append(use)
    for change in adjustments:
        changes[change.employee_id, change.comp_type].append(change)
    out = {}
    for pair in pairs:
        kind = kinds[pair[1]]
        factor = Decimal(60) if settings(kind)['balance_unit'] == 'hour' else Decimal(480)
        try:
            book = settle_overdraft(make_book(accounts[pair], credit_rows[pair], held[pair], changes[pair]), day)
        except LeaveUsageError:
            for row in accounts[pair].values():
                out[row.id] = dict(on_date=day, remaining_amount=None, expired_unused_minutes=None,
                                   message='调休记录待核对，请先查看转入及使用明细。')
            continue
        valid, expired = defaultdict(Decimal), defaultdict(Decimal)
        for _, lot in eligible(book, day):
            valid[lot.year] += lot.minutes
        for lot in book.values():
            if lot.end and day > lot.end and lot.minutes > 0:
                expired[lot.year] += lot.minutes
        for year, row in accounts[pair].items():
            amount = (valid[year] / factor).quantize(Decimal('.000001'))
            out[row.id] = dict(on_date=day, remaining_amount=float(amount), expired_unused_minutes=str(expired[year]))
    return out


async def assign(db, employee_id, kind, calc, quotas):
    sources, managed = await allocate(db, employee_id, kind, daily_minutes(calc), quotas)
    calc['comp_sources'] = sources
    return managed


async def allocate(db, employee_id, kind, by_day, quotas, *, allow_overdraft=True):
    from app.services.leave_reconciliation import require_review
    from app.services.leave_usage import LeaveUsageError
    book = await lots(db, employee_id, kind, quotas)
    overdraft = overdraft_minutes(kind) if allow_overdraft else Decimal(0)
    charges = defaultdict(Decimal)
    sources = defaultdict(Decimal)
    for day, requested in sorted(by_day.items()):
        choices = eligible(settle_overdraft(book, day), day)
        net = sum((lot.minutes for key,lot in choices), Decimal(0))
        if requested > net + overdraft:
            raise LeaveUsageError(f'{day} 可用调休不足，请核对已转入、已预占、到期和可透支的额度。')
        remaining = Decimal(requested)
        for key, lot in choices:
            positive = max(lot.minutes, Decimal(0))
            take = min(remaining, positive)
            if take:
                book[key].minutes -= take
                sources[key] += take
                charges[lot.year] += take
                remaining -= take
            if not remaining:
                break
        if remaining:
            year = day.year
            if year not in quotas:
                quotas[year] = await quota_for_year(db, employee_id, kind, year)
            key = f'advance:{year}:{day}'
            if key not in book:
                book[key] = Lot(year, day, None, Decimal(0))
            book[key].minutes -= remaining
            sources[key] += remaining
            charges[year] += remaining
    for year in charges:
        await require_review(db, quotas[year])
    return ({key:str(value) for key,value in sources.items()},
            {str(year):str(ledger_days(value)) for year,value in charges.items()})
