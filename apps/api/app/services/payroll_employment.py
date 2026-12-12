"""离职后的计薪期间：只生成工资依据，不补排班、打卡或产量。"""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from app.core.employment_dates import employment_day
from app.models.system import Employee
from app.services.payroll_basis import DAILY_WORK_HOURS, STANDARD_WORKDAYS
from app.services.rule_versions import digest

POLICY = 'payroll-last-pay-date-v1'


def last_pay_day(employee):
    value = getattr(employee, 'last_pay_date', None)
    if value is None:
        return employment_day(employee.leave_date) if employee.leave_date else None
    pay = employment_day(value)
    if not employee.hire_date or not employee.leave_date:
        raise ValueError('请先补齐入职日期和最后工作日期，再核对最后计薪日期')
    return pay


def explicit_pay_end(employee):
    return getattr(employee, 'last_pay_date', None) is not None


def employment_context(employee, start, end):
    hire = employment_day(employee.hire_date) if employee.hire_date else None
    work = employment_day(employee.leave_date) if employee.leave_date else None
    pay = last_pay_day(employee)
    first = max(start, hire) if hire else start
    work_end = min(end, work) if work else end
    pay_end = min(end, pay) if pay else end
    pay_work_end = min(work_end, pay_end)
    continuation_start = max(first, work + timedelta(days=1)) if work else end + timedelta(days=1)
    continuation_days = max(0, (pay_end - continuation_start).days + 1) if explicit_pay_end(employee) else 0
    return dict(policy=POLICY, hire_date=hire.isoformat() if hire else None,
        last_work_date=work.isoformat() if work else None, last_pay_date=pay.isoformat() if pay else None,
        start_date=start.isoformat(), end_date=end.isoformat(),
        work_start=first.isoformat(), work_end=work_end.isoformat(),
        employed_days=max(0, (pay_end-first).days+1), work_calendar_days=max(0,(work_end-first).days+1),
        pay_work_calendar_days=max(0,(pay_work_end-first).days+1),
        continuation_start=continuation_start.isoformat() if continuation_days else None,
        continuation_end=pay_end.isoformat() if continuation_days else None,
        continuation_days=continuation_days)


def attendance_rows(employee, rows):
    if not explicit_pay_end(employee):
        return rows
    work = employment_day(employee.leave_date) if employee.leave_date else None
    hire = employment_day(employee.hire_date) if employee.hire_date else None
    pay = last_pay_day(employee)
    return [r for r in rows if (work is None or r.work_date <= work) and (pay is None or r.work_date <= pay) and (hire is None or r.work_date >= hire)]


async def previous_work_ranges(db, employee, start, end):
    if not explicit_pay_end(employee) or not employee.hire_date or employment_day(employee.hire_date) <= start:
        return []
    from app.services.payroll_tenures import terms_in_window
    from app.services.payroll_insurance import PayrollBasisError
    try:
        terms = await terms_in_window(db, employee, start, end)
    except PayrollBasisError as exc:
        raise ValueError(str(exc)) from None
    return [(max(start, person.hire_date), min(end, person.leave_date)) for person, _, _ in terms[:-1]
            if start <= person.leave_date]


async def pay_period_rows(db, employee, rows, start, end):
    previous = await previous_work_ranges(db, employee, start, end)
    selected = attendance_rows(employee, rows)
    if not previous:
        return selected
    return sorted(selected + [r for r in rows if any(a <= r.work_date <= b for a, b in previous)],
                  key=lambda r: r.work_date)


def continue_salary_fields(fields, employee, start, end):
    """在原工作期折算之上接续待遇；真实工时/天数与加班字段保持原值。"""
    if not explicit_pay_end(employee):
        return fields
    context = employment_context(employee, start, end)
    calendar_days = Decimal((end - start).days + 1)
    result = dict(fields, employed_days=Decimal(context['employed_days']))
    if not context['pay_work_calendar_days']:
        # 原通用缺记录回退天数不适用于明确停止考勤后的月份。
        result['actual_days'] = Decimal(0)
    limit = Decimal(context['employed_days']) / calendar_days
    extra = Decimal(context['continuation_days']) / calendar_days
    result['attendance_factor'] = min(limit, fields['attendance_factor'] + extra).quantize(Decimal('.0001'), rounding=ROUND_HALF_UP)
    return result


def period_fields(profile, attendance, period, employee, window, *, day_count: Decimal = STANDARD_WORKDAYS,
                  daily_hours: Decimal = DAILY_WORK_HOURS):
    from app.services.payroll_inputs import build_payroll_fields
    from app.services.payroll_dst_attendance import fixed_minutes
    from app.services.payroll_insurance import Workload, proration_factor
    start, end = window.start, window.end
    context = employment_context(employee, start, end)
    employed = context['pay_work_calendar_days']
    fields = build_payroll_fields(
        profile=profile, attendance=attendance, period=period, employed_days=employed,
        standard_workdays=day_count, monthly_salary_days=day_count, daily_work_hours=daily_hours,
    )
    if window.basis is not None:
        calendar_days = (end - start).days + 1
        fields['calendar_days'] = Decimal(calendar_days)
        fields['attendance_factor'] = proration_factor(Workload(
            work_date=end, standard_workdays=fields['standard_workdays'],
            daily_work_hours=fields['daily_work_hours'], actual_work_minutes=fixed_minutes(attendance),
            standard_minutes=attendance.standard_minutes, employed_days=employed, calendar_days=calendar_days,
        ))
    return continue_salary_fields(fields, employee, start, end)


async def snapshot(db, employee_id, start, end):
    from app.services.attendance_freshness import snapshot as original_snapshot
    employee = await db.get(Employee, employee_id)
    if not explicit_pay_end(employee):
        return await original_snapshot(db, employee_id, start, end)
    context = employment_context(employee, start, end)
    # 原考勤服务负责最后工作日裁剪、零日报及employment_cutoff；工资不另造空日报来源。
    source_end = min(end, last_pay_day(employee))
    previous = await previous_work_ranges(db, employee, start, end)
    source = await original_snapshot(db, employee_id, start, source_end, previous_work_ranges=previous)
    if previous:
        context['previous_work_ranges'] = [[str(a), str(b)] for a, b in previous]
    if not isinstance(source.get('employment_cutoff'), dict):
        raise ValueError('考勤依据尚未接入最后工作日期，请在同版程序中重新核对后试算工资')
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


async def detail_status(db, detail, start, end, window, *, scheme=None, calendar_cache=None):
    if detail.attendance_period_basis != window.basis:
        return '这名员工本期工资采用的考勤期间已变化，请重新试算后再锁定。'
    message = await attendance_detail_status(db, detail, window.start, window.end)
    if message:
        return message
    from app.services.payroll_rate_segments import rate_status
    employee = await db.get(Employee, detail.employee_id)
    try:
        await ensure_payroll_sources(db, employee, start, end, task_id=detail.task_id, attendance_dates=(window.start, window.end))
    except ValueError as exc:
        return str(exc)
    return await rate_status(db, detail, window.start, window.end, scheme=scheme, calendar_cache=calendar_cache)


async def attendance_detail_status(db, detail, start, end, *, require_no_absence=False):
    from app.services.attendance_freshness import detail_status as original_status, status, AttendanceInputError
    employee = await db.get(Employee, detail.employee_id)
    has_explicit_pay_end = explicit_pay_end(employee)
    if (not require_no_absence and not has_explicit_pay_end
            and not (detail.attendance_snapshot or {}).get('payroll_employment')):
        return await original_status(db, detail, start, end)
    try:
        current = await snapshot(db, detail.employee_id, start, end)
        context = employment_context(employee, start, end)
    except (AttendanceInputError, ValueError) as exc:
        return str(exc)
    if current != detail.attendance_snapshot:
        return '最后工作日期、最后计薪日期或考勤已变化，请重新试算工资后再锁定'
    previous = (current.get('payroll_employment') or {}).get('previous_work_ranges')
    if previous:
        source_start, source_end = start, end
    elif require_no_absence and not has_explicit_pay_end:
        source_start, source_end = start, end
    elif context['pay_work_calendar_days']:
        from datetime import date
        source_start = date.fromisoformat(context['work_start'])
        source_end = min(date.fromisoformat(context['work_end']), last_pay_day(employee))
    else:
        return None
    rows, _ = await status(db, [detail.employee_id], source_start, source_end)
    if previous:
        rows = await pay_period_rows(db, employee, rows, start, end)
    from app.services.exempt_attendance_result import display
    unresolved = [r for r in rows if display(r)['is_missing_punch'] and getattr(r,'closing_result',None) is None]
    if unresolved:
        return f'{min(r.work_date for r in unresolved)}仍缺卡，请先补卡或在考勤锁定中核对，再重新试算工资'
    if require_no_absence and (
        (current.get('closing_attendance') or {}).get('absent_minutes', 0)
        or any(display(row)['is_absent'] for row in rows)
    ):
        return '本次考勤仍有旷工，请核对旷工工资依据后重新试算'
    return None


async def ensure_payroll_sources(db, employee, start, end, *, items=None, task_id=None, attendance_dates=None):
    """反序日期不能让已发生来源被整月排除；只提示需要明确的支付归属，不猜金额。"""
    if not explicit_pay_end(employee) or not employee.leave_date:
        return
    pay, work = last_pay_day(employee), employment_day(employee.leave_date)
    attendance_start, attendance_end = attendance_dates or (start, end)
    if pay >= work or pay >= max(end, attendance_end):
        return
    from sqlalchemy import select, or_
    from app.models.attendance import AttendanceSpecial, DailyAttendance
    from app.models.piecework import PieceworkSheet
    from app.services.piecework import latest_version, review_of, check_version, check_review
    period = start.strftime('%Y-%m')
    sheet = await db.scalar(select(PieceworkSheet).where(PieceworkSheet.employee_id==employee.id, PieceworkSheet.period==period))
    if pay < end and sheet is not None:
        version = await latest_version(db, sheet.id)
        review = await review_of(db, version.id) if version is not None else None
        if version is not None and review is not None and review.action=='approved':
            check_version(version); check_review(version, review)
            if version.amount > 0:
                if pay < start:
                    raise ValueError(f'{period}已有审核通过的计件金额，但该月份晚于最后计薪日期；请核对这笔已发生收入如何处理，本次未按0忽略，也未自动移到其他月份，原记录保留')
                raise ValueError(f'{period}已有审核通过的计件金额，但最后计薪日期早于最后工作日期，月度产量无法确认属于截止日前还是之后；请核对计件明细及对应工资处理，本次未采用，原记录保留')
    first = max(attendance_start, pay+timedelta(days=1))
    if first > attendance_end:
        return
    special = await db.scalar(select(AttendanceSpecial.id).where(AttendanceSpecial.employee_id==employee.id,
        AttendanceSpecial.special_type=='overtime', AttendanceSpecial.status=='approved',
        AttendanceSpecial.start_date.between(first,attendance_end)).limit(1))
    minutes = await db.scalar(select(DailyAttendance.id).where(DailyAttendance.employee_id==employee.id,
        DailyAttendance.work_date.between(first,attendance_end),or_(DailyAttendance.workday_ot_minutes>0,
        DailyAttendance.restday_ot_minutes>0,DailyAttendance.holiday_ot_minutes>0)).limit(1))
    if special is not None or minutes is not None:
        raise ValueError('最后计薪日期之后仍有加班记录或加班结果，请核对相应工资处理；本次未采用，原考勤和加班记录保留')
    if items is None and task_id is not None:
        from app.models.payroll import SalaryItem, PayrollTask
        items = (await db.scalars(select(SalaryItem).join(PayrollTask, PayrollTask.scheme_id==SalaryItem.scheme_id)
            .where(PayrollTask.id==task_id))).all()
    if items is not None:
        from app.services.payroll_calc import collect_references
        from app.services.expr import ExpressionError
        try:
            refs = {item.code:set(collect_references(item.formula)) for item in items}
        except ExpressionError:
            raise ValueError('工资公式尚需核对，无法确认最后计薪日期之后的实际工时如何处理，请核对原方案') from None
        for _ in items:
            for code, used in refs.items():
                refs[code] = used.union(*(refs.get(name,set()) for name in used))
        actual_based = any(item.item_type=='income' and refs[item.code]&{'actual_minutes','actual_days'} for item in items)
        if actual_based:
            later_rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==employee.id,
                DailyAttendance.work_date.between(first,attendance_end)))).all()
            from app.services.exempt_attendance_result import display, invalid
            if any(invalid(row) for row in later_rows):
                raise ValueError('最后计薪日期之后的出勤依据尚需核对，请先核对这段实际工作和对应工资，本次未按0忽略')
            if any(display(row)['actual_minutes'] > 0 for row in later_rows):
                raise ValueError('工资方案按实际工时或天数计薪，但最后计薪日期之后仍有真实出勤；请核对这段工资如何处理，本次未按0忽略，原考勤保留')
