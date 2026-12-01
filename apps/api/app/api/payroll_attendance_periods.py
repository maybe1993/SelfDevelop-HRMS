"""在考勤设置中为员工指定本期工资采用哪一个完整考勤周期。"""
from datetime import date

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.core.login_access import current_login
from app.models.attendance import AttendancePeriod
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.payroll_attendance_period import PayrollAttendancePeriod as Assignment
from app.models.system import Employee
from app.services.attendance_freshness import lock_employees, lock_sources
from app.services.employee_access import employee_access
from app.services.makeup_completion import scoped
from app.services.payroll_attendance_periods import saved_window
from app.services.schedule_period_rules import complete_window, period_snapshot

router = APIRouter(prefix='/api/v1/payroll/attendance-periods', tags=['payroll-attendance-periods'])
READ = 'payroll:attendance_period_read'
WRITE = 'payroll:attendance_period_write'
MONTH = r'^[0-9]{4}-(0[1-9]|1[0-2])$'


class AssignmentInput(BaseModel):
    employee_ids: list[StrictInt] = Field(min_length=1)
    period_id: StrictInt
    start_date: date
    end_date: date
    pay_month: str = Field(pattern=MONTH)


def selection_error(message):
    return ApiError('PAYROLL_ATTENDANCE_PERIOD_INVALID', message, 409)


def matches(period, excluded, employee):
    return employee.id not in excluded and scoped(period, employee)


@router.get('/options')
async def options(db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission(WRITE):
        raise Forbidden(WRITE)
    access = await employee_access(db, principal)
    employees = (await db.scalars(select(Employee).where(access.predicate()).order_by(Employee.employee_no))).all()
    periods = (await db.scalars(select(AttendancePeriod).where(AttendancePeriod.status=='active')
                               .order_by(AttendancePeriod.id))).all()
    allowed = []
    for period in periods:
        try:
            source = period_snapshot(period)
            if any(matches(period, source['exclude_employee_ids'], emp) for emp in employees):
                allowed.append(dict(id=period.id,name=period.name))
        except ValueError:
            continue
    return dict(employees=[dict(id=e.id, employee_no=e.employee_no, name=e.name) for e in employees], periods=allowed)


@router.get('')
async def list_assignments(db: DbSession, principal: CurrentPrincipal, month: str = Query(pattern=MONTH)):
    if not principal.has_permission(READ):
        raise Forbidden(READ)
    access = await employee_access(db, principal)
    rows = (await db.execute(select(Assignment, Employee.name).join(Employee, Employee.id==Assignment.employee_id)
        .where(Assignment.pay_month==month, Assignment.active, access.predicate()).order_by(Employee.employee_no))).all()
    return [dict(id=row.id, employee_id=row.employee_id, employee_name=name, period_name=row.period_name,
                 start_date=row.start_date,end_date=row.end_date,pay_month=row.pay_month) for row,name in rows]


@router.post('')
async def save_assignments(body: AssignmentInput, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission(WRITE):
        raise Forbidden(WRITE)
    if len(set(body.employee_ids)) != len(body.employee_ids) or min(body.employee_ids) < 1:
        raise selection_error('员工名单有重复或无效内容，请重新选择。')
    try:
        date.fromisoformat(body.pay_month+'-01')
    except ValueError:
        raise selection_error('请选择有效的工资月份。') from None
    access = await employee_access(db, principal)
    await access.require_ids(db, body.employee_ids)
    await lock_sources(db)
    employees = await lock_employees(db, body.employee_ids, no_key=True)
    period = await db.scalar(select(AttendancePeriod).where(AttendancePeriod.id==body.period_id,
        AttendancePeriod.status=='active').with_for_update(read=True))
    if period is None:
        raise selection_error('所选考勤周期不存在或已停用。')
    try:
        source = period_snapshot(period)
        if not all(matches(period,source['exclude_employee_ids'],emp) for emp in employees):
            raise ValueError('所选员工中有人不适用这一考勤周期，请核对人员范围。')
        complete_window(period,body.start_date,body.end_date)
    except ValueError as error:
        raise selection_error(str(error)) from None

    locked = (await db.execute(select(PayrollDetail.period, PayrollDetail.attendance_period_basis)
        .join(PayrollTask, PayrollTask.id==PayrollDetail.task_id)
        .where(PayrollDetail.employee_id.in_(body.employee_ids), PayrollTask.status=='locked'))).all()
    for month,basis in locked:
        try:
            original = saved_window(month,basis)
        except ValueError as error:
            raise selection_error(str(error)) from None
        if month == body.pay_month or (original.start <= body.end_date and original.end >= body.start_date):
            raise selection_error('已锁定工资使用了所选员工的这个月份或这段考勤，请核对原工资。')
    existing = (await db.scalars(select(Assignment).where(Assignment.employee_id.in_(body.employee_ids),
        Assignment.active, (Assignment.pay_month==body.pay_month) |
        ((Assignment.start_date<=body.end_date) & (Assignment.end_date>=body.start_date))))).all()
    replacements = {}
    for row in existing:
        if row.pay_month != body.pay_month:
            raise selection_error(f'同一段考勤已分配给 {row.pay_month} 工资，同一员工不能重复计算。')
        replacements[row.employee_id] = row
    pending = []
    for emp in employees:
        old = replacements.get(emp.id)
        if old and (old.period_id,old.period_name,old.start_date,old.end_date) == (period.id,period.name,body.start_date,body.end_date):
            continue
        if old:
            old.active = False
        pending.append(Assignment(employee_id=emp.id, pay_month=body.pay_month, period_id=period.id,
            period_name=period.name, start_date=body.start_date, end_date=body.end_date, actor_id=principal.user_id))
    await db.flush()
    db.add_all(pending)
    await db.flush()
    await current_login(request, db, lock=True)
    await (await employee_access(db, principal)).require_ids(db, body.employee_ids)
    await db.commit()
    return dict(count=len(employees))
