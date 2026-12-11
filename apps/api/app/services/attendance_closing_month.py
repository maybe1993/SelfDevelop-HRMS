"""锁定核定后的月报按有效日报读取；原月报不刷新、不覆盖。"""
from sqlalchemy import select
from app.models.attendance import DailyAttendance, LeaveRecord
from app.services.attendance_freshness import snapshot, lock_sources, lock_employees
from app.services.payroll_inputs import aggregate_attendance


async def current(db, employee_id, start, end):
    await lock_sources(db)
    await lock_employees(db,[employee_id])
    checked=await snapshot(db,employee_id,start,end)
    if 'closing_attendance' not in checked:
        return None
    rows=(await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==employee_id,
        DailyAttendance.work_date.between(start,end)).execution_options(populate_existing=True))).all()
    from app.models.system import Employee
    from app.services.attendance_punctuality import measured_totals, presentation
    from app.services.employment_cutoffs import filter_work_rows, work_range
    person = await db.get(Employee,employee_id)
    rows = await filter_work_rows(db, rows)
    first,last = work_range(person,start,end)
    totals=aggregate_attendance(rows)
    leaves=(await db.scalars(select(LeaveRecord).where(LeaveRecord.employee_id==employee_id,
        LeaveRecord.status=='approved',LeaveRecord.start_date<=end,LeaveRecord.end_date>=start))).all()
    # 沿用原月报的假别天数分月口径；不改变申请、额度或已锁工资。
    leave_days={}
    for leave in leaves:
        days=float(leave.leave_days or 0)
        if leave.start_date>=first and leave.end_date<=last:
            amount=days
        else:
            span=(min(leave.end_date,last)-max(leave.start_date,first)).days+1
            amount=round(days*span/max(1,(leave.end_date-leave.start_date).days+1),2)
        if amount>0:leave_days[leave.leave_type]=round(leave_days.get(leave.leave_type,0)+amount,2)
    closed=checked['closing_attendance']
    return dict(processing_kind='closing',should_come_days=totals.scheduled_days,
        actual_days=round(totals.actual_minutes/480,1),actual_minutes=totals.actual_minutes,
        workday_ot_minutes=totals.workday_ot_minutes,restday_ot_minutes=totals.restday_ot_minutes,
        holiday_ot_minutes=totals.holiday_ot_minutes,late_minutes=totals.late_minutes,
        early_leave_minutes=totals.early_leave_minutes,absent_days=float(totals.absent_days),
        missing_punch_days=totals.missing_punch_days,leave_days_by_type=leave_days,
        confirmed_absent_minutes=closed['absent_minutes'],confirmed_days=closed['days'],
        **measured_totals([presentation(row) for row in rows]))
