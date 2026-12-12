"""按薪资方案读取本期折算天数，保留实际采用的日期依据。"""
from datetime import date, timedelta

from sqlalchemy import select

from app.core.employment_dates import employment_day
from app.models.attendance import AttendanceShift, ShiftSchedule
from app.services.attendance_freshness import lock_sources
from app.services.payroll_basis import DAILY_WORK_HOURS, STANDARD_WORKDAYS
from app.services.payroll_insurance import PayrollBasisError
from app.services.schedule_calendar import basis as work_calendar_basis
from app.services.shift_definition import shift_from_row


async def _scheduled_basis(db, employee, start: date, end: date) -> list[dict]:
    if employee.status == 'left' and (not employee.hire_date or not employee.leave_date):
        raise PayrollBasisError('已离职员工的入职日期或最后工作日期不完整，请先核对员工档案。')
    hire = employment_day(employee.hire_date) if employee.hire_date else None
    last_work = employment_day(employee.leave_date) if employee.leave_date else None
    if hire and last_work and last_work < hire:
        raise PayrollBasisError('最后工作日期早于入职日期，请先核对员工档案。')
    first = max(start, hire) if hire else start
    last = min(end, last_work) if last_work else end
    if first > last:
        return []

    rows = await db.execute(select(ShiftSchedule, AttendanceShift).outerjoin(
        AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id,
    ).where(
        ShiftSchedule.employee_id == employee.id,
        ShiftSchedule.work_date >= first,
        ShiftSchedule.work_date <= last,
    ).execution_options(populate_existing=True))
    by_date = {schedule.work_date: (schedule, shift) for schedule, shift in rows}
    result = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        if day not in by_date:
            raise PayrollBasisError(f'{day} 缺少排班，请补齐该员工的工作班或休息班，再试算工资。')
        schedule, shift = by_date[day]
        if shift is None or shift.status != 'active':
            raise PayrollBasisError(f'{day} 的排班引用了停用或不存在的班次，请更换有效班次后再试算工资。')
        try:
            shift_from_row(shift)
        except ValueError as exc:
            raise PayrollBasisError(f'{day} 的排班班次需要核对：{exc}') from None
        result.append(dict(date=day.isoformat(), schedule_id=schedule.id, shift_id=shift.id,
                           shift_kind=shift.shift_kind))
    return result


async def resolve_day_count(db, *, scheme, employee, start: date, end: date,
                            calendar_cache=None, lock=False) -> dict:
    """返回可比较的计薪天数依据，日期范围由工资采用的考勤期间提供。"""
    if end < start:
        raise PayrollBasisError('工资采用的考勤结束日期早于开始日期，请先核对考勤期间。')
    mode = getattr(scheme, 'day_count_mode', 'fixed_21_75')
    proof = dict(mode=mode, start_date=start.isoformat(), end_date=end.isoformat())
    hours = getattr(scheme, 'daily_work_hours', DAILY_WORK_HOURS)
    if hours is None or not 0 < hours <= 24:
        raise PayrollBasisError('请核对工资方案的每日标准工时，须大于 0 且不超过 24 小时。')
    # 历史方案为 8 小时，继续使用原有记录格式，避免旧工资需重新核对。
    if hours != DAILY_WORK_HOURS:
        proof['daily_work_hours'] = format(hours, '.2f')
    if mode == 'fixed_21_75':
        return dict(proof, days=str(STANDARD_WORKDAYS))
    if mode == 'calendar_days':
        return dict(proof, days=str((end - start).days + 1))
    if mode not in ('workdays', 'scheduled_days'):
        raise PayrollBasisError('薪资方案的计薪天数方式无法识别，请核对方案。')

    # 单独调用时可先取与日历和排班写入共用的事务锁。
    if lock:
        await lock_sources(db)
    if mode == 'workdays':
        calendar_id = getattr(scheme, 'work_calendar_id', None)
        if calendar_id is None:
            raise PayrollBasisError('薪资方案未选择工作日历，请指定日历后再试算工资。')
        cache_key = (calendar_id, start, end, hours)
        if calendar_cache is not None and cache_key in calendar_cache:
            return calendar_cache[cache_key]
        try:
            basis = await work_calendar_basis(db, calendar_id, start, end)
        except ValueError as exc:
            raise PayrollBasisError(f'工资采用的工作日历需要核对：{exc}') from None
        days = sum(day['kind'] == 'work' for day in basis['days'])
        if not days:
            raise PayrollBasisError('本期工作日历没有工作日，无法按工作日天数折算工资。')
        result = dict(proof, days=str(days), calendar_basis=basis)
        if calendar_cache is not None:
            calendar_cache[cache_key] = result
        return result

    try:
        basis = await _scheduled_basis(db, employee, start, end)
    except ValueError as exc:
        raise PayrollBasisError(str(exc)) from None
    days = sum(day['shift_kind'] != 'rest' for day in basis)
    if not days:
        raise PayrollBasisError('该员工本期没有工作班，无法按排班天数折算工资。')
    return dict(proof, days=str(days), schedule_basis=basis)
