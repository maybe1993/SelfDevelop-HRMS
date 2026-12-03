"""综合工时的周期预览。只核对既有资料，由以后独立的期末办理使用。"""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
import re

from sqlalchemy import select

from app.core.employment_dates import employment_day
from app.models.attendance import AttendanceShift, PunchRecord, ShiftSchedule
from app.models.hr import LifecycleEvent
from app.services.attendance_freshness import status as attendance_status
from app.services.employment_cutoffs import shanghai_today
from app.services.exempt_attendance_result import display
from app.services.payroll_overtime_compensation import SCENES, locked_day_compensations, verified_compensation_views
from app.services.rule_versions import digest


MONTH = r'^[0-9]{4}-(0[1-9]|1[0-2])$'


def month_start(value):
    if not isinstance(value, str) or not re.fullmatch(MONTH, value) or value.startswith('0000'):
        raise ValueError('请填写有效的月份，格式为 YYYY-MM。')
    return date.fromisoformat(f'{value}-01')


def period_window(month, effective_month, cycle_months):
    selected = month_start(month)
    try:
        effective = month_start(effective_month)
    except ValueError:
        raise ValueError('请为综合工时方案填写有效的生效月。') from None
    if type(cycle_months) is not int or not 1 <= cycle_months <= 12:
        raise ValueError('核算周期月数无法核对，请检查综合工时方案。')
    months = (selected.year - effective.year) * 12 + selected.month - effective.month
    if months < 0:
        raise ValueError('所选月份早于综合工时方案生效月。')
    first_month = (effective.year - 1) * 12 + effective.month - 1 + months // cycle_months * cycle_months
    last_month = first_month + cycle_months - 1
    first_year, first_offset = divmod(first_month, 12)
    last_year, last_offset = divmod(last_month, 12)
    if last_year >= date.max.year:
        raise ValueError('核算周期超出可选择的日期范围。')
    last_day = monthrange(last_year + 1, last_offset + 1)[1]
    return date(first_year + 1, first_offset + 1, 1), date(last_year + 1, last_offset + 1, last_day)


def includes_employee(rule, employee):
    try:
        values = json.loads(rule.scope_values) if rule.scope_values else []
    except (TypeError, ValueError):
        return None
    if (rule.scope_type not in ('employee', 'position') or rule.scope_relation not in ('or', 'and')
            or not isinstance(values, list) or not values
            or any(type(value) is not int or value < 1 for value in values)
            or (rule.scope_relation == 'and' and len(set(values)) > 1)):
        return None
    return (employee.id if rule.scope_type == 'employee' else employee.position_id) in values


def _result(start=None, end=None):
    return dict(start_date=start, end_date=end, status='needs_review', standard_minutes=None,
                actual_minutes=None, difference_minutes=None, paid_overtime_minutes=None,
                comp_overtime_minutes=None, remaining_excess_minutes=None, unassigned_overtime_minutes=None, issues=[])


def _fixed_standard(rule, period_days, employment_days):
    hours = rule.standard_hours
    if (not isinstance(hours, Decimal) or not hours.is_finite() or not 0 <= hours <= 2000
            or rule.prorate_mode != 'natural_day'):
        raise ValueError('固定周期标准工时或任职折算方式无法核对，请检查综合工时方案。')
    minutes = hours * 60 * Decimal(employment_days) / period_days
    return int(minutes.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


async def _employment_window(db, rule, employee, start, end):
    if employee.hire_date is None or (employee.status == 'left' and employee.leave_date is None):
        raise ValueError('员工档案缺少入职日期或最后工作日期，请联系 HR 补全后再核对工时。')
    events = (await db.scalars(select(LifecycleEvent).where(
        LifecycleEvent.employee_id == employee.id, LifecycleEvent.effective_date >= start,
        LifecycleEvent.action.in_(('transfer', 'rehire'))))).all()
    if any(event.action == 'rehire' for event in events):
        raise ValueError('期间或之后有返聘，原任职期间需要核对后再计算。')
    if rule.scope_type == 'position' and any(event.position_before != event.position_after for event in events):
        raise ValueError('期间或之后有岗位变化，请先核对员工在原期间适用的综合工时方案。')
    first = max(start, employment_day(employee.hire_date))
    last = min(end, employment_day(employee.leave_date)) if employee.leave_date else end
    if first > last:
        raise ValueError('员工在所选核算周期没有在岗日期。')
    return first, last


async def _has_crossing_sources(db, employee_id, start, end):
    """自然日口径只在不需要把原日报拆到相邻周期时直接使用。"""
    from app.services.leave_work_minutes import work_intervals
    from app.services.shift_definition import shift_from_row

    previous = start - timedelta(days=1) if start > date.min else None
    following = end + timedelta(days=1) if end < date.max else None
    edges = {previous, start, end, following} - {None}
    joined = (await db.execute(select(ShiftSchedule.work_date, AttendanceShift)
        .join(AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id)
        .where(ShiftSchedule.employee_id == employee_id, ShiftSchedule.work_date.in_(edges)))).all()
    for day, shift in joined:
        # 同一天恰好是两个边界时也分别检查。
        intervals = work_intervals(shift_from_row(shift))
        if ((day in (start, following) and any(left < 0 for left, _ in intervals))
                or (day in (previous, end) and any(right > 1440 for _, right in intervals))):
            return True
    punches = await db.scalar(select(PunchRecord.id).where(PunchRecord.employee_id == employee_id,
        PunchRecord.work_date.in_((previous, end)), PunchRecord.punch_minute >= 1440,
        PunchRecord.effective()).limit(1))
    return punches is not None


async def _verified_daily(db, employee_id, first, last):
    rows, pending = await attendance_status(db, [employee_id], first, last)
    if pending:
        _, day = min(pending)
        raise ValueError(f'{day}的考勤需要重新计算。请先在考勤工作台核对。')
    by_day = {}
    for row in rows:
        if row.work_date in by_day:
            raise ValueError(f'{row.work_date}存在重复日报，暂不能核对工时。')
        by_day[row.work_date] = row
    ordered = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        row = by_day.get(day)
        if row is None:
            raise ValueError(f'{day}缺少日报，请补齐工作班或休息班后重算考勤。')
        if not row.shift_id:
            raise ValueError(f'{day}缺少班次依据，请核对该日排班。')
        ordered.append(row)
    return ordered


def _daily_minutes(row):
    result = display(row)
    minutes = [result.get('standard_minutes'), result.get('actual_minutes')]
    if any(type(value) is not int or not 0 <= value <= 2880 for value in minutes):
        raise ValueError(f'{row.work_date}的标准或实际工时无法核对。')
    return result


def _recorded_overtime(row):
    values = [getattr(row, f'{kind}_ot_minutes') for kind in SCENES]
    if any(type(value) is not int or not 0 <= value <= 1440 for value in values) or sum(values) > 1440:
        raise ValueError(f'{row.work_date}的加班分钟有误，请核对日报。')
    return sum(values)


async def _compensations(db, rows, result):
    views = await verified_compensation_views(db, rows)
    try:
        locked = await locked_day_compensations(db, [(row.employee_id, row.work_date) for row in rows])
    except ValueError:
        locked = None
        result['issues'].append('锁定工资的考勤期间或加班明细无法核对，请联系薪资专员。')
    credited_total = 0
    paid_total = 0 if locked is not None else None
    sources = []
    unassigned = 0
    for row in rows:
        recorded = _recorded_overtime(row)
        choices = None
        paid_minutes = 0
        view = views.get(row.id, {})
        credited = view.get('effective_minutes', 0) if view.get('pay_mode') == 'compensatory' else 0
        if view.get('state') == 'review':
            credited_total = None
            result['issues'].append(f'{row.work_date}的加班规则或调休转入来源无法核对。')
        elif credited_total is not None:
            credited_total += credited

        if paid_total is not None:
            # 同一工资任务中的重复回读只计一次，多任务或旧证据不能拼成确认值。
            choices = {(entry['task_id'], entry['pay_mode'], entry['effective_minutes'])
                       for entry in locked.get((row.employee_id, row.work_date), ())}
            paid = [entry for entry in choices if entry[1] == 'ot_pay']
            if any(entry[1] == 'unknown' for entry in choices) or len(paid) > 1:
                paid_total = None
                result['issues'].append(f'{row.work_date}的锁定工资缺少可核对的加班日来源或存在重复，请联系薪资专员。')
            elif paid:
                paid_minutes = paid[0][2]
                paid_total += paid_minutes
                if paid[0][2] > recorded or credited or row.closing_result or row.public_result or row.exempt_result:
                    result['issues'].append(f'{row.work_date}的已补偿时段需要与当前出勤核对，暂不能确认剩余超出量。')
        if credited and (row.closing_result or row.public_result or row.exempt_result):
            result['issues'].append(f'{row.work_date}的已转调休时段需要与处理后的出勤核对。')
        unassigned += max(0, recorded - credited - paid_minutes)
        sources.append((row.id, row.work_date.isoformat(), row.basis_event_id, row.input_signature,
                        _daily_minutes(row), recorded, credited, sorted(choices or ())))
    result['paid_overtime_minutes'] = paid_total
    result['comp_overtime_minutes'] = credited_total
    if paid_total is not None and credited_total is not None:
        result['unassigned_overtime_minutes'] = unassigned
    return sources


async def preview(db, rule, employee, month, *, internal=False):
    result = _result()
    try:
        start, end = period_window(month, rule.effective_month, rule.cycle_months)
    except ValueError as exc:
        result['issues'].append(str(exc))
        return result
    result = _result(start, end)
    if rule.status != 'active':
        result['issues'].append('综合工时方案尚未启用。')
        return result
    if includes_employee(rule, employee) is not True:
        result['issues'].append('请核对这名员工是否适用该综合工时方案。')
        return result

    try:
        first, last = await _employment_window(db, rule, employee, start, end)
        if rule.standard_hours_mode == 'fixed':
            result['standard_minutes'] = _fixed_standard(rule, (end - start).days + 1, (last - first).days + 1)
        elif rule.standard_hours_mode != 'shift':
            raise ValueError('标准工时方式无法核对，请检查综合工时方案。')
        if last >= shanghai_today():
            raise ValueError('核算期间尚未结束，期内实际工时待考勤结果齐全后核对。')
        if rule.holiday_hours_mode not in ('natural_day', 'schedule_day'):
            raise ValueError('节假日工时归属方式无法核对，请检查综合工时方案。')
        if rule.holiday_hours_mode == 'natural_day' and await _has_crossing_sources(db, employee.id, first, last):
            raise ValueError('周期边界有跨夜记录，需先核对按自然日拆分的工时来源。')
        rows = await _verified_daily(db, employee.id, first, last)
        minutes = [_daily_minutes(row) for row in rows]
        if rule.standard_hours_mode == 'shift':
            result['standard_minutes'] = sum(row['standard_minutes'] for row in minutes)
        if any(row.get('is_missing_punch') for row in minutes):
            raise ValueError('该期间还有待核对的缺卡，暂不能确认实际工时。')
        result['actual_minutes'] = sum(row['actual_minutes'] for row in minutes)
        result['difference_minutes'] = result['actual_minutes'] - result['standard_minutes']
        sources = await _compensations(db, rows, result)
    except (ArithmeticError, TypeError, ValueError) as exc:
        result['issues'].append(str(exc))
        return result

    if not result['issues']:
        result['remaining_excess_minutes'] = max(0, result['difference_minutes']
            - result['paid_overtime_minutes'] - result['comp_overtime_minutes'])
        result['source_digest'] = digest([rule.id, rule.updated_at.isoformat(), employee.id,
            start.isoformat(), end.isoformat(),
            result['standard_minutes'], result['actual_minutes'], result['paid_overtime_minutes'],
            result['comp_overtime_minutes'], sources])
        result['status'] = 'ready'
        if internal:
            result['_sources'] = sources
    return result
