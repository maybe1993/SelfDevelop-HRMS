"""按工资月份核对一个员工的日报；自然月报、考勤锁和工资均不写入。"""
from datetime import date

from fastapi import APIRouter, Query, Request
from sqlalchemy import select, text

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.attendance import DailyAttendance
from app.models.payroll import PayrollDetail, PayrollTask
from app.services.attendance_freshness import snapshot
from app.services.attendance_locks import employee_periods
from app.services.attendance_punctuality import display_punctuality, period_punctuality
from app.services.employee_access import employee_access
from app.services.employment_cutoffs import filter_work_rows
from app.services.exempt_attendance_result import display
from app.services.payroll_attendance_periods import attendance_windows, saved_window
from app.services.payroll_inputs import aggregate_attendance, period_bounds
from app.services.payroll_insurance import PayrollBasisError
from app.services.payroll_overtime_compensation import check_records
from app.services.secondment import has_split_windows

router = APIRouter(prefix='/api/v1', tags=['attendance'])


async def _period(db, eid, month):
    previous = (await db.scalars(select(PayrollDetail.attendance_period_basis)
        .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id).where(
            PayrollDetail.employee_id == eid, PayrollDetail.period == month, PayrollTask.status == 'locked'))).all()
    if not previous:
        return (await attendance_windows(db, [eid], month))[eid]
    windows = [saved_window(month, item) for item in previous]
    if any(w != windows[0] for w in windows[1:]):
        raise ValueError('这位员工本月保存过不同的考勤日期，请先联系人事核对。')
    return windows[0]


async def _review(db, employee, month):
    result = dict(employee_id=employee.id, employee_name=employee.name, pay_month=month,
                  period_name=None, start_date=None, end_date=None, locked_periods=[], totals=None, days=[])
    try:
        window = await _period(db, employee.id, month)
        start, end = window.start, window.end
        if end == date.max:
            raise ValueError('这个月份超出系统支持的考勤日期。')
        period_name = (window.basis.get('period_name') or '已指定的考勤周期') if window.basis else '自然月'
        result.update(start_date=start, end_date=end, period_name=period_name)
        locks = [dict(start_date=max(str(start), p['start_date']), end_date=min(str(end), p['end_date']))
                 for p in await employee_periods(db, employee.id, start, end)
                 if p['start_date'] <= str(end) and p['end_date'] >= str(start)]
        result['locked_periods'] = locks
        checked = await snapshot(db, employee.id, start, end, next_step='查看本期考勤')
        rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == employee.id,
            DailyAttendance.work_date.between(start, end)).order_by(DailyAttendance.work_date))).all()
        rows = await filter_work_rows(db, rows)
        await check_records(db, rows)
        totals = aggregate_attendance(rows)
    except (ValueError, PayrollBasisError) as exc:
        return {**result, 'status':'review', 'message':str(exc)}
    days = []
    measured = []
    for row in rows:
        value = display(row)
        measured.append(display_punctuality(row, value))
        day = str(row.work_date)
        handling = ('closing' if row.closing_result is not None else 'public' if row.public_result is not None
                    else 'exempt' if row.exempt_result is not None else 'daily')
        days.append(dict(work_date=day, source=handling, locked=any(p['start_date'] <= day <= p['end_date'] for p in locks),
            standard_minutes=value['standard_minutes'], actual_minutes=value['actual_minutes'],
            leave_minutes=value['leave_minutes'], missing_punch=bool(value['is_missing_punch']),
            confirmed_absent_minutes=row.closing_result['absent_minutes'] if handling=='closing' else 0))
    result.update(status='ready', message=None, days=days, totals=dict(
        days_with_record=totals.days_with_record, scheduled_days=totals.scheduled_days,
        punctuality=period_punctuality(measured),
        standard_minutes=totals.standard_minutes, actual_minutes=totals.actual_minutes,
        leave_minutes=totals.leave_minutes, payable_overtime_minutes=totals.total_ot_minutes,
        late_minutes=totals.late_minutes, early_leave_minutes=totals.early_leave_minutes,
        missing_punch_days=totals.missing_punch_days, confirmed_absent_minutes=totals.absent_minutes,
        closing_days=(checked.get('closing_attendance') or {}).get('days', 0)))
    return result


async def _start(request, db, month):
    try:
        period_bounds(month)
    except (ValueError, PayrollBasisError):
        raise ApiError('INVALID_PAY_MONTH','请选择有效的工资月份。',422) from None
    # 与排班、来源变更、锁定及工资计算使用同一个锁；多个查看请求可以同时读取。
    await db.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext('hrms-attendance-inputs'))"))
    await current_login(request, db)


@router.get('/attendance/payroll-month-review')
async def payroll_month_review(request: Request, db: DbSession, principal: CurrentPrincipal,
                              employee_id: int = Query(gt=0), pay_month: str = Query(pattern=r'^[0-9]{4}-[0-9]{2}$')):
    if not principal.has_permission('attendance:read'):
        raise Forbidden('attendance:read')
    await _start(request, db, pay_month)
    access = await employee_access(db, principal)
    employee = await access.employee(db, employee_id)
    if not access.unrestricted:
        try:
            window = await _period(db, employee.id, pay_month)
        except (ValueError, PayrollBasisError):
            window = saved_window(pay_month, None)
        if await has_split_windows(db, {employee.id: window}):
            raise NotFound('借调月份请从借调分段查看本部门考勤。')
    return await _review(db, employee, pay_month)


@router.get('/my/attendance/payroll-month-review')
async def own_payroll_month_review(request: Request, db: DbSession, principal: CurrentPrincipal,
                                  pay_month: str = Query(pattern=r'^[0-9]{4}-[0-9]{2}$')):
    from app.api.employee import _require_employee
    if not principal.has_permission('portal:access'):
        raise Forbidden('portal:access')
    await _start(request, db, pay_month)
    employee = await _require_employee(db, principal)
    return await _review(db, employee, pay_month)
