"""工资月份与员工考勤日期分开保存，历史工资使用自己的依据。"""
from dataclasses import dataclass
from datetime import date

from sqlalchemy import or_, select

from app.models.payroll_attendance_period import PayrollAttendancePeriod as Assignment
from app.services.payroll_inputs import period_bounds


@dataclass(frozen=True)
class AttendanceWindow:
    start: date
    end: date
    basis: dict | None


def saved_window(month, basis):
    if basis is None:
        return AttendanceWindow(*period_bounds(month), None)
    try:
        first = date.fromisoformat(basis['start_date'])
        last = date.fromisoformat(basis['end_date'])
        if basis['pay_month'] == month and first <= last and int(basis['assignment_id']) > 0:
            return AttendanceWindow(first, last, basis)
    except (KeyError, TypeError, ValueError):
        pass
    raise ValueError('原工资采用的考勤日期无法核对，请先检查原工资依据。')


def statement_dates(detail):
    """始终按该工资单保存的依据显示；旧工资沿用原自然月。"""
    try:
        window = saved_window(detail.period, detail.attendance_period_basis)
    except ValueError:
        return None
    return dict(start_date=window.start.isoformat(), end_date=window.end.isoformat())


def window_for(row):
    return AttendanceWindow(row.start_date, row.end_date, dict(assignment_id=row.id, period_id=row.period_id,
        period_name=row.period_name, pay_month=row.pay_month, start_date=str(row.start_date), end_date=str(row.end_date)))


async def attendance_windows(db, employee_ids, pay_month):
    natural = saved_window(pay_month, None)
    result = {}
    if not employee_ids:
        return result
    rows = (await db.scalars(select(Assignment).where(Assignment.employee_id.in_(employee_ids), Assignment.active,
        or_(Assignment.pay_month <= pay_month,
            (Assignment.start_date <= natural.end) & (Assignment.end_date >= natural.start))))).all()
    needs_assignment = set()
    for row in rows:
        if row.pay_month == pay_month:
            result[row.employee_id] = window_for(row)
        else:
            needs_assignment.add(row.employee_id)
    missing = needs_assignment - result.keys()
    if missing:
        raise ValueError(f'{pay_month} 有 {len(missing)} 位员工需要明确本月采用的考勤周期，请先在考勤设置中指定，再办理本期工资。')
    return {eid:result.get(eid, natural) for eid in employee_ids}


async def explicitly_covers_employment(db, employee, pay_month, hire, last):
    row = await db.scalar(select(Assignment.id).where(Assignment.employee_id == employee.id,
        Assignment.pay_month == pay_month, Assignment.active, Assignment.start_date <= last,
        Assignment.end_date >= hire))
    return row is not None
