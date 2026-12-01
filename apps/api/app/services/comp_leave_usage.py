"""按可用日期和到期先后占用调休。预占和释放沿用原请假使用记录。"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from sqlalchemy import select

from app.models.attendance import LeaveQuota, LeaveUsage
from app.models.comp_credit import OvertimeLeaveCredit as Credit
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
    dates = {(row.quota_id, row.work_date): row for row in events}
    book = {}
    exact_in = defaultdict(Decimal)
    quota_years = {row.id: year for year,row in quotas.items()}
    for (qid, day), row in dates.items():
        year = quota_years[qid]
        exact_in[year] += row.credited_minutes
        book[f'day:{qid}:{day}'] = Lot(year, day, row.expires_on, row.credited_minutes)

    usage_rows = (await db.scalars(select(LeaveUsage).where(LeaveUsage.employee_id == employee_id,
        LeaveUsage.leave_type == kind.key, LeaveUsage.state.in_(('reserved', 'used'))))).all()
    managed_days = defaultdict(Decimal)
    held = defaultdict(Decimal)
    for usage in usage_rows:
        allocations = usage.calculation.get('comp_sources')
        if allocations is None:
            continue
        for key, amount in allocations.items():
            held[key] += Decimal(amount)
        for year, days in usage.calculation['managed'].items():
            managed_days[int(year)] += Decimal(days)
    for year,q in quotas.items():
        historical_used = q.used_days + q.reserved_days - managed_days[year]
        legacy = (q.granted_days - ledger_days(exact_in[year]) - historical_used) * 480
        book[f'old:{year}'] = Lot(year, date(year,1,1), None, legacy)
        book[f'advance:{year}'] = Lot(year, date(year,1,1), None, Decimal(0))
    for key, minutes in held.items():
        if key not in book:
            from app.services.leave_usage import LeaveUsageError
            raise LeaveUsageError('原调休占用找不到对应额度，请联系 HR 核对。')
        book[key].minutes -= minutes
    return book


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
    return sum((lot.minutes for key,lot in eligible(book, day)), Decimal(0))


async def assign(db, employee_id, kind, calc, quotas):
    from app.services.leave_reconciliation import require_review
    from app.services.leave_usage import LeaveUsageError
    book = await lots(db, employee_id, kind, quotas)
    charges = defaultdict(Decimal)
    sources = defaultdict(Decimal)
    for day, requested in sorted(daily_minutes(calc).items()):
        choices = eligible(book, day)
        net = sum((lot.minutes for key,lot in choices), Decimal(0))
        if requested > net + overdraft_minutes(kind):
            raise LeaveUsageError(f'{day} 可用调休不足，请核对已转入、已预占、到期和可透支的额度。')
        remaining = Decimal(requested)
        debt = -sum((min(lot.minutes, Decimal(0)) for key, lot in choices), Decimal(0))
        for key, lot in choices:
            positive = max(lot.minutes, Decimal(0))
            cover = min(positive, debt)
            debt -= cover
            take = min(remaining, positive-cover)
            if take:
                lot.minutes -= take
                sources[key] += take
                charges[lot.year] += take
                remaining -= take
            if not remaining:
                break
        if remaining:
            year = day.year
            if year not in quotas:
                quotas[year] = await quota_for_year(db, employee_id, kind, year)
            key = f'advance:{year}'
            if key not in book:
                book[key] = Lot(year, date(year,1,1), None, Decimal(0))
            book[key].minutes -= remaining
            sources[key] += remaining
            charges[year] += remaining
    for year in charges:
        await require_review(db, quotas[year])
    calc['comp_sources'] = {key:str(value) for key,value in sources.items()}
    return {str(year):str(ledger_days(value)) for year,value in charges.items()}
