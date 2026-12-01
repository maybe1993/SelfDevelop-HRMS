"""离职后的计薪期间：只生成工资依据，不补排班、打卡或产量。"""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from app.core.employment_dates import employment_day
from app.models.system import Employee
from app.services.rule_versions import digest

POLICY = 'payroll-last-pay-date-v1'


def last_pay_day(employee):
    value = getattr(employee, 'last_pay_date', None)
    if value is None:
        return employment_day(employee.leave_date) if employee.leave_date else None
    pay = employment_day(value)
    if not employee.hire_date or not employee.leave_date:
        raise ValueError('请先补齐入职日期和最后工作日期，再核对最后计薪日期')
    hire, work = employment_day(employee.hire_date), employment_day(employee.leave_date)
    if work < hire or pay < work:
        raise ValueError('最后计薪日期不能早于最后工作日期，请先核对离职资料')
    return pay


def explicit_pay_end(employee):
    return getattr(employee, 'last_pay_date', None) is not None


def employment_context(employee, start, end):
    hire = employment_day(employee.hire_date) if employee.hire_date else None
    work = employment_day(employee.leave_date) if employee.leave_date else None
    pay = last_pay_day(employee)
    if explicit_pay_end(employee) and (hire is None or work is None or work < hire or pay < work):
        raise ValueError('最后计薪日期或最后工作日期不完整、先后不符，请先核对离职资料')
    first = max(start, hire) if hire else start
    work_end = min(end, work) if work else end
    pay_end = min(end, pay) if pay else end
    continuation_start = max(first, work + timedelta(days=1)) if work else end + timedelta(days=1)
    continuation_days = max(0, (pay_end - continuation_start).days + 1) if explicit_pay_end(employee) else 0
    return dict(policy=POLICY, hire_date=hire.isoformat() if hire else None,
        last_work_date=work.isoformat() if work else None, last_pay_date=pay.isoformat() if pay else None,
        start_date=start.isoformat(), end_date=end.isoformat(),
        work_start=first.isoformat(), work_end=work_end.isoformat(),
        employed_days=max(0, (pay_end-first).days+1), work_calendar_days=max(0,(work_end-first).days+1),
        continuation_start=continuation_start.isoformat() if continuation_days else None,
        continuation_end=pay_end.isoformat() if continuation_days else None,
        continuation_days=continuation_days)


def attendance_rows(employee, rows):
    if not explicit_pay_end(employee):
        return rows
    work = employment_day(employee.leave_date) if employee.leave_date else None
    hire = employment_day(employee.hire_date) if employee.hire_date else None
    return [r for r in rows if (work is None or r.work_date <= work) and (hire is None or r.work_date >= hire)]


def continue_salary_fields(fields, employee, start, end):
    """在原工作期折算之上接续待遇；真实工时/天数与加班字段保持原值。"""
    if not explicit_pay_end(employee):
        return fields
    context = employment_context(employee, start, end)
    calendar_days = Decimal(end.day)
    result = dict(fields, employed_days=Decimal(context['employed_days']))
    if not context['work_calendar_days']:
        # 原通用缺记录回退天数不适用于明确停止考勤后的月份。
        result['actual_days'] = Decimal(0)
    if context['continuation_days']:
        limit = Decimal(context['employed_days']) / calendar_days
        extra = Decimal(context['continuation_days']) / calendar_days
        result['attendance_factor'] = min(limit, fields['attendance_factor'] + extra).quantize(Decimal('.0001'), rounding=ROUND_HALF_UP)
    return result


async def snapshot(db, employee_id, start, end):
    from app.services.attendance_freshness import snapshot as original_snapshot
    employee = await db.get(Employee, employee_id)
    if not explicit_pay_end(employee):
        return await original_snapshot(db, employee_id, start, end)
    context = employment_context(employee, start, end)
    if context['work_calendar_days']:
        from datetime import date
        source = await original_snapshot(db, employee_id, date.fromisoformat(context['work_start']), date.fromisoformat(context['work_end']))
    else:
        source = dict(version=2, digest=digest([]), days=0)
    return dict(source, version=3, digest=digest(dict(attendance=source, payroll_employment=context)),
        attendance_source_digest=source['digest'], payroll_employment=context)


async def checked_snapshot(db, *args):
    from app.services.attendance_freshness import AttendanceInputError
    try:
        return await snapshot(db, *args)
    except (AttendanceInputError, ValueError) as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('ATTENDANCE_NOT_CURRENT', str(exc), status=409) from None


async def detail_status(db, detail, start, end):
    from app.services.attendance_freshness import detail_status as original_status, status, AttendanceInputError
    employee = await db.get(Employee, detail.employee_id)
    if not explicit_pay_end(employee) and not (detail.attendance_snapshot or {}).get('payroll_employment'):
        return await original_status(db, detail, start, end)
    try:
        current = await snapshot(db, detail.employee_id, start, end)
        context = employment_context(employee, start, end)
    except (AttendanceInputError, ValueError) as exc:
        return str(exc)
    if current != detail.attendance_snapshot:
        return '最后工作日期、最后计薪日期或考勤已变化，请重新试算工资后再锁定'
    if context['work_calendar_days']:
        from datetime import date
        rows, _ = await status(db, [detail.employee_id], date.fromisoformat(context['work_start']), date.fromisoformat(context['work_end']))
        from app.services.exempt_attendance_result import display
        unresolved = [r for r in rows if display(r)['is_missing_punch'] and getattr(r,'closing_result',None) is None]
        if unresolved:
            return f'{min(r.work_date for r in unresolved)}仍缺卡，请先补卡或在考勤锁定中核对，再重新试算工资'
    return None
