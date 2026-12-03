"""借调登记、部门考勤回读与同一工资单的分段核对。"""
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import or_, select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.employment_dates import employment_day
from app.core.login_access import current_login
from app.models.attendance import DailyAttendance
from app.models.payroll import PayrollDetail, PayrollTask, SalaryScheme
from app.models.secondment import EmployeeSecondment, SecondmentPayrollAllocation
from app.models.system import Department, Employee
from app.services import secondment, secondment_payroll
from app.services.attendance_freshness import lock_sources
from app.services.employee_access import employee_access
from app.services.exempt_attendance_result import display
from app.services.field_visibility import require_visible
from app.services.payroll_attendance_periods import saved_window
from app.services.rule_versions import digest


router = APIRouter(prefix='/api/v1', tags=['secondments'])
MONTH = r'^\d{4}-(0[1-9]|1[0-2])$'
AMOUNT_PERMISSION = 'payroll:view_amount'


def require_permission(principal, code):
    if not principal.has_permission(code):
        raise Forbidden(code)


def require_secondment_list(principal):
    if not any(principal.has_permission(code) for code in (secondment.MANAGE, 'attendance:read', 'payroll:read')):
        raise Forbidden(secondment.MANAGE)


def month_window(period, basis=None):
    try:
        return saved_window(period, basis)
    except (ValueError, OverflowError):
        raise secondment.needs_review('工资月份或考勤日期无法核对，请重新选择。') from None


def for_department(department_id):
    return or_(EmployeeSecondment.home_department_id == department_id,
               EmployeeSecondment.host_department_id == department_id)


async def recheck_current_actor(request, db, principal):
    await db.flush()
    await current_login(request, db, lock=True)
    if principal.employee_id is not None:
        await db.get(Employee, principal.employee_id, populate_existing=True)
    return await employee_access(db, principal)


async def check_participants(access, db, home, host):
    await access.require_department(db, home)
    await access.require_department(db, host)


def registration(loan):
    return {'id': loan.id, 'employee_id': loan.employee_id,
            'home_department_id': loan.home_department_id, 'host_department_id': loan.host_department_id,
            'start_date': loan.start_date, 'end_date': loan.end_date, 'reason': loan.reason,
            'cancelled': loan.cancelled_at is not None, 'cancel_reason': loan.cancel_reason}


class NewSecondment(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    employee_id: StrictInt = Field(gt=0)
    host_department_id: StrictInt = Field(gt=0)
    start_date: date
    end_date: date
    reason: str = Field(min_length=1, max_length=300)


class Reason(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=300)


@router.post('/hr/secondments', status_code=201)
async def create(payload: NewSecondment, request: Request, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, secondment.MANAGE)
    await (await employee_access(db, principal)).require_ids(db, [payload.employee_id])
    if payload.end_date < payload.start_date:
        raise secondment.needs_review('结束日期不能早于开始日期。')
    await lock_sources(db)
    employee = await db.get(Employee, payload.employee_id, with_for_update=True, populate_existing=True)
    if employee is None or employee.department_id is None:
        raise NotFound(secondment.MISSING)
    await check_participants(await employee_access(db, principal), db, employee.department_id, payload.host_department_id)
    if employee.department_id == payload.host_department_id:
        raise secondment.needs_review('借入部门须与员工原部门不同。')
    host = await db.get(Department, payload.host_department_id)
    if host.status != 'active' or employee.status not in ('active', 'probation'):
        raise secondment.needs_review('请核对在职员工和启用的借入部门。')
    if (employee.hire_date is None or employment_day(employee.hire_date) > payload.start_date
            or (employee.leave_date and employment_day(employee.leave_date) < payload.end_date)):
        raise secondment.needs_review('借调日期须在员工任职日期内。')
    await secondment.ensure_payroll_open(db, employee.id, payload.start_date, payload.end_date)
    if await db.scalar(secondment.active_in(employee.id, payload.start_date, payload.end_date).limit(1)) is not None:
        raise secondment.needs_review('同一员工的借调日期重叠，请先核对已有记录。')
    loan = EmployeeSecondment(**payload.model_dump(), home_department_id=employee.department_id,
                              created_by=principal.user_id)
    db.add(loan)
    await check_participants(await recheck_current_actor(request, db, principal), db,
                             loan.home_department_id, loan.host_department_id)
    await db.commit()
    return registration(loan)


@router.post('/hr/secondments/{secondment_id}/cancel')
async def cancel(secondment_id: int, payload: Reason, request: Request, db: DbSession, principal: CurrentPrincipal):
    require_permission(principal, secondment.MANAGE)
    await lock_sources(db)
    loan = await db.get(EmployeeSecondment, secondment_id, with_for_update=True, populate_existing=True)
    if loan is None:
        raise NotFound(secondment.MISSING)
    await check_participants(await employee_access(db, principal), db, loan.home_department_id, loan.host_department_id)
    if loan.cancelled_at is None:
        await secondment.ensure_payroll_open(db, loan.employee_id, loan.start_date, loan.end_date)
        loan.cancelled_at = datetime.now(timezone.utc)
        loan.cancelled_by = principal.user_id
        loan.cancel_reason = payload.reason
    await check_participants(await recheck_current_actor(request, db, principal), db,
                             loan.home_department_id, loan.host_department_id)
    await db.commit()
    return registration(loan)


@router.get('/hr/secondments')
async def list_secondments(db: DbSession, principal: CurrentPrincipal,
                           department_id: int = Query(gt=0), period: str = Query(pattern=MONTH)):
    require_secondment_list(principal)
    access = await employee_access(db, principal)
    await access.require_department(db, department_id)
    window = month_window(period)
    rows = (await db.execute(select(EmployeeSecondment, Employee).join(Employee, EmployeeSecondment.employee_id == Employee.id)
        .where(for_department(department_id), EmployeeSecondment.cancelled_at.is_(None),
               EmployeeSecondment.start_date <= window.end, EmployeeSecondment.end_date >= window.start)
        .order_by(EmployeeSecondment.start_date, EmployeeSecondment.id))).all()
    return {'department_id': department_id, 'period': period, 'items': [
        {'id': loan.id, 'employee_id': employee.id, 'employee_no': employee.employee_no, 'employee_name': employee.name}
        for loan, employee in rows]}


@router.get('/hr/secondments/departments')
async def department_options(db: DbSession, principal: CurrentPrincipal):
    require_secondment_list(principal)
    access = await employee_access(db, principal)
    query = select(Department.id, Department.name, Department.status).order_by(Department.sort_no, Department.id)
    if not access.unrestricted:
        query = query.where(Department.id.in_(access.departments))
    return {'items': [dict(row) for row in (await db.execute(query)).mappings()]}


async def scoped_loan(db, principal, secondment_id, department_id):
    await (await employee_access(db, principal)).require_department(db, department_id)
    row = (await db.execute(select(EmployeeSecondment, Employee).join(Employee, EmployeeSecondment.employee_id == Employee.id)
        .where(EmployeeSecondment.id == secondment_id, EmployeeSecondment.cancelled_at.is_(None),
               for_department(department_id)))).one_or_none()
    if row is None:
        raise NotFound(secondment.MISSING)
    return row


async def scoped_segments(db, loan, employee, window, department_id):
    if loan.start_date > window.end or loan.end_date < window.start:
        raise NotFound(secondment.MISSING)
    return secondment.department_segments(await secondment.employee_segments(db, employee, window.start, window.end), department_id)


@router.get('/attendance/secondments/{secondment_id}/days')
async def attendance_days(secondment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
                          department_id: int = Query(gt=0), period: str = Query(pattern=MONTH)):
    require_permission(principal, 'attendance:read')
    loan, employee = await scoped_loan(db, principal, secondment_id, department_id)
    segments = await scoped_segments(db, loan, employee, month_window(period), department_id)
    clauses = [DailyAttendance.work_date.between(part.start_date, part.end_date) for part in segments]
    rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == employee.id,
             or_(*clauses)).order_by(DailyAttendance.work_date))).all()
    keys = ('standard_minutes', 'actual_minutes', 'late_minutes', 'early_leave_minutes', 'leave_minutes', 'is_missing_punch')
    overtime = ('workday_ot_minutes', 'restday_ot_minutes', 'holiday_ot_minutes')
    items = []
    for row in rows:
        value = display(row)
        items.append({'work_date': row.work_date, **{key: value[key] for key in keys},
                      **{key: getattr(row, key) for key in overtime}})
    await (await recheck_current_actor(request, db, principal)).require_department(db, department_id)
    return {'employee_id': employee.id, 'period': period, 'department_id': department_id,
            'segments': [part.as_dict() for part in segments], 'items': items}


@router.get('/payroll/secondments/{secondment_id}/details')
async def department_payroll(secondment_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
                             department_id: int = Query(gt=0), period: str = Query(pattern=MONTH),
                             task_id: int | None = Query(default=None, gt=0)):
    require_permission(principal, 'payroll:read')
    require_visible(principal, AMOUNT_PERMISSION, 'payroll')
    loan, employee = await scoped_loan(db, principal, secondment_id, department_id)
    query = select(PayrollDetail).join(PayrollTask, PayrollTask.id == PayrollDetail.task_id).where(
        PayrollDetail.employee_id == employee.id, PayrollDetail.period == period,
        PayrollTask.status.in_(('calculated', 'locked')))
    if task_id is not None:
        query = query.where(PayrollDetail.task_id == task_id)
    options = (await db.scalars(query.order_by(PayrollDetail.id).limit(2))).all()
    if not options:
        raise NotFound('这个工资月份还没有可核对的工资草稿。')
    if len(options) != 1:
        raise secondment.needs_review('这个月份有多份工资方案，请选择本次要核对的工资任务。')
    detail = options[0]
    window = month_window(period, detail.attendance_period_basis)
    if loan.start_date > window.end or loan.end_date < window.start:
        raise NotFound(secondment.MISSING)
    segments = await secondment.employee_segments(db, employee, window.start, window.end)
    secondment.department_segments(segments, department_id)
    value = await secondment_payroll.review(db, detail, window, segments)
    access = await recheck_current_actor(request, db, principal)
    await access.require_department(db, department_id)
    result = {'period': period, 'employee_id': employee.id, 'department_id': department_id,
              'status': detail.status, 'review_pending': bool(value.pending),
              'segments': secondment_payroll.segment_view(value, department_id)}
    if access.unrestricted:
        result['review_detail_id'] = detail.id
    return result


@router.get('/payroll/secondments/{secondment_id}/tasks')
async def department_tasks(secondment_id: int, db: DbSession, principal: CurrentPrincipal,
                           department_id: int = Query(gt=0), period: str = Query(pattern=MONTH)):
    require_permission(principal, 'payroll:read')
    require_visible(principal, AMOUNT_PERMISSION, 'payroll')
    loan, employee = await scoped_loan(db, principal, secondment_id, department_id)
    rows = (await db.execute(select(PayrollDetail, PayrollTask.id, SalaryScheme.name).join(
        PayrollTask, PayrollTask.id == PayrollDetail.task_id).join(SalaryScheme, SalaryScheme.id == PayrollTask.scheme_id)
        .where(PayrollDetail.employee_id == employee.id, PayrollDetail.period == period,
               PayrollTask.status.in_(('calculated', 'locked'))).order_by(PayrollTask.id.desc()))).all()
    items = []
    for detail, task_id, scheme_name in rows:
        window = month_window(period, detail.attendance_period_basis)
        if (loan.start_date <= window.end and loan.end_date >= window.start and any(
                item.department_id == department_id for item in await secondment.employee_segments(
                    db, employee, window.start, window.end))):
            items.append({'id': task_id, 'scheme_name': scheme_name})
    return {'items': items}


async def payroll_reviewer(db, principal, permission):
    require_permission(principal, permission)
    require_visible(principal, AMOUNT_PERMISSION, 'payroll')
    if not (await employee_access(db, principal)).unrestricted:
        raise NotFound('请由负责全公司的薪资专员核对工资分段。')


async def company_review(db, detail_id):
    detail = await db.get(PayrollDetail, detail_id)
    if detail is None:
        raise NotFound(secondment.MISSING)
    task = await db.get(PayrollTask, detail.task_id)
    if task is None or task.status not in ('calculated', 'locked'):
        raise NotFound('该工资任务没有可核对的工资草稿。')
    employee = await db.get(Employee, detail.employee_id)
    window = month_window(detail.period, detail.attendance_period_basis)
    segments = await secondment.employee_segments(db, employee, window.start, window.end)
    if not segments:
        raise NotFound(secondment.MISSING)
    value = await secondment_payroll.review(db, detail, window, segments)
    saved = value.saved
    token = digest({'source': value.token, 'prior': saved.allocations if saved is not None else {}})
    return detail, value, token


def review_response(detail, value, token):
    return {'detail_id': detail.id, 'period': detail.period, 'status': detail.status, 'token': token,
            'segments': secondment_payroll.segment_view(value),
            'source_current': value.source_current, 'editable_items': sorted(value.editable_codes),
            'unassigned': [secondment_payroll.line_summary(item, item.amount) for item in value.pending],
            'personal_items': [secondment_payroll.line_summary(item, item.amount) for item in value.private],
            'statement': {key: str(getattr(detail, key)) for key in ('gross_pay', 'si_employee', 'hf_employee', 'tax', 'net_pay')}}


@router.get('/payroll/secondment-review/{detail_id}')
async def payroll_review(detail_id: int, db: DbSession, principal: CurrentPrincipal):
    await payroll_reviewer(db, principal, 'payroll:read')
    return review_response(*await company_review(db, detail_id))


class AllocationRequest(Reason):
    expected_token: str = Field(pattern='^[0-9a-f]{64}$')
    items: dict[str, list[Decimal]] = Field(min_length=1)


@router.put('/payroll/secondment-review/{detail_id}')
async def record_allocations(detail_id: int, payload: AllocationRequest, request: Request,
                             db: DbSession, principal: CurrentPrincipal):
    await payroll_reviewer(db, principal, 'payroll:write')
    await lock_sources(db)
    detail, value, token = await company_review(db, detail_id)
    if detail.status != 'draft' or payload.expected_token != token:
        raise secondment.needs_review('原工资或分段记录已经变化，请重新读取草稿。')
    if not value.source_current:
        raise secondment.needs_review('考勤或原工资依据已变化，请核对后重新试算。')
    saved = value.saved
    previous = saved.allocations if saved is not None and saved.basis_digest == value.token else {}
    adjustable = {item.item_code: item.amount for item in value.lines if item.item_code in value.editable_codes}
    if set(payload.items) - adjustable.keys():
        raise secondment.needs_review('只能登记待核对的分段项目。个人个税及参保金额保留在整单。')
    updated = dict(previous)
    for code, amounts in payload.items.items():
        if secondment_payroll.manual_parts(amounts, adjustable[code], len(value.ranges)) is None:
            raise secondment.needs_review('分段数量或金额合计与原月度项目不一致，请重新核对。')
        updated[code] = [format(amount, '.4f') for amount in amounts]
    if saved is None:
        saved = SecondmentPayrollAllocation(payroll_detail_id=detail.id)
        db.add(saved)
    saved.basis_digest, saved.allocations = value.token, updated
    saved.reason, saved.recorded_by = payload.reason, principal.user_id
    access = await recheck_current_actor(request, db, principal)
    if not access.unrestricted:
        raise NotFound('请由负责全公司的薪资专员核对工资分段。')
    await db.commit()
    return review_response(*await company_review(db, detail_id))
