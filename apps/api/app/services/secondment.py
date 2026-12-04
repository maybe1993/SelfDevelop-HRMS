"""借调只改变有效日期内的部门核对归属。"""
from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, func, or_, select, true

from app.api.auth import ApiError
from app.api.deps import NotFound
from app.core.employment_dates import employment_day
from app.models.hr import LifecycleEvent
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.secondment import EmployeeSecondment
from app.services.payroll_attendance_periods import saved_window


MANAGE = 'employee:secondment_manage'
MISSING = '没有找到负责范围内的借调资料。'


def needs_review(message):
    return ApiError('SECONDMENT_REVIEW_REQUIRED', message, 409)


def active_in(employee_id, first, last):
    return select(EmployeeSecondment).where(
        EmployeeSecondment.employee_id == employee_id,
        EmployeeSecondment.cancelled_at.is_(None),
        EmployeeSecondment.start_date <= last,
        EmployeeSecondment.end_date >= first,
    ).order_by(EmployeeSecondment.start_date, EmployeeSecondment.id)


async def ensure_payroll_open(
    db, employee_id, first, last, *,
    conflict=needs_review, overlap_message='借调日期涉及已锁定工资，请由薪资专员核对原记录。',
):
    details = await db.scalars(select(PayrollDetail).join(PayrollTask, PayrollTask.id == PayrollDetail.task_id).where(
        PayrollDetail.employee_id == employee_id,
        or_(PayrollDetail.status.in_(('locked', 'adjusted')), PayrollTask.status == 'locked')))
    for detail in details:
        try:
            window = saved_window(detail.period, detail.attendance_period_basis)
        except ValueError:
            raise conflict('原工资的考勤期间无法核对，请由薪资专员确认已锁定资料。') from None
        if window.start <= last and window.end >= first:
            raise conflict(overlap_message)


async def has_split_payroll(db, detail):
    """给整单旧入口使用：有借调归属时，部门角色走分段入口。"""
    try:
        window = saved_window(detail.period, detail.attendance_period_basis)
    except (ValueError, OverflowError):
        return bool(await db.scalar(select(EmployeeSecondment.id).where(
            EmployeeSecondment.employee_id == detail.employee_id, EmployeeSecondment.cancelled_at.is_(None)).limit(1)))
    return await db.scalar(active_in(detail.employee_id, window.start, window.end).limit(1)) is not None


async def split_payroll_employees(db, windows):
    if not windows:
        return set()
    first = min(window.start for window in windows.values())
    last = max(window.end for window in windows.values())
    candidates = await db.scalars(select(EmployeeSecondment).where(EmployeeSecondment.employee_id.in_(windows),
        EmployeeSecondment.cancelled_at.is_(None), EmployeeSecondment.start_date <= last, EmployeeSecondment.end_date >= first))
    return {loan.employee_id for loan in candidates
            if loan.start_date <= windows[loan.employee_id].end and loan.end_date >= windows[loan.employee_id].start}


async def has_split_windows(db, windows):
    return bool(await split_payroll_employees(db, windows))


def split_payroll_predicate():
    """让任务汇总和批量整单在汇总前就排除借调月份。"""
    basis = PayrollDetail.attendance_period_basis
    first = basis['start_date'].as_string()
    last = basis['end_date'].as_string()
    date_pattern = r'^\d{4}-\d{2}-\d{2}$'
    structured = func.coalesce(and_(first.op('~')(date_pattern), last.op('~')(date_pattern), first <= last,
        basis['pay_month'].as_string() == PayrollDetail.period, basis['assignment_id'].as_string().op('~')(r'^[1-9]\d*$')), False)
    # 自然月的上界用于 ISO 文本比较，即使月份实际少于 31 日也能覆盖整月。
    overlap = or_(
        and_(basis.is_(None), or_(~PayrollDetail.period.op('~')(r'^\d{4}-(0[1-9]|1[0-2])$'),
             and_(func.to_char(EmployeeSecondment.start_date, 'YYYY-MM-DD') <= func.concat(PayrollDetail.period, '-31'),
                  func.to_char(EmployeeSecondment.end_date, 'YYYY-MM-DD') >= func.concat(PayrollDetail.period, '-01')))),
        and_(basis.is_not(None), or_(~structured, and_(func.to_char(EmployeeSecondment.start_date, 'YYYY-MM-DD') <= last,
             func.to_char(EmployeeSecondment.end_date, 'YYYY-MM-DD') >= first))),
    )
    return select(EmployeeSecondment.id).where(EmployeeSecondment.employee_id == PayrollDetail.employee_id,
        EmployeeSecondment.cancelled_at.is_(None), overlap).exists()


async def require_whole_payroll(db, access, detail, *, message='工资单不存在或无权访问'):
    if not access.unrestricted and await has_split_payroll(db, detail):
        raise NotFound(message)


@dataclass(frozen=True)
class Segment:
    department_id: int
    start_date: date
    end_date: date

    def as_dict(self):
        return {'department_id': self.department_id,
                'start_date': self.start_date.isoformat(), 'end_date': self.end_date.isoformat()}


def date_segments(first, last, loans, movements=(), *, home_department_id=None):
    """在重叠日期内借入部门优先，其他日期沿用有依据的原部门。"""
    if not loans and not movements and home_department_id is None:
        return []
    home = home_department_id
    if movements:
        home = movements[0].department_before
    elif loans and home is None:
        home = loans[0].home_department_id
    if home is None:
        raise needs_review('本期原部门资料不完整，请由人事专员核对。')

    # 开始日期包含当天；结束日后一天开始重新归属。
    boundaries = {first.toordinal(), last.toordinal() + 1}
    for loan in loans:
        boundaries.add(max(first, loan.start_date).toordinal())
        boundaries.add(min(last, loan.end_date).toordinal() + 1)
    for movement in movements:
        boundaries.add(movement.effective_date.toordinal())
    dates = sorted(boundaries)
    result = []
    for first_day, next_start in zip(dates, dates[1:]):
        start = date.fromordinal(first_day)
        for move in movements:
            if move.effective_date == start:
                if move.department_before != home or move.department_after is None:
                    raise needs_review('本期部门调动记录需要核对。')
                home = move.department_after
        matches = [loan for loan in loans if loan.start_date <= start <= loan.end_date]
        if len(matches) > 1 or (matches and matches[0].home_department_id != home):
            raise needs_review('借调与原部门记录存在冲突，请由人事专员核对。')
        department_id = matches[0].host_department_id if matches else home
        end = date.fromordinal(next_start - 1)
        if result and result[-1].department_id == department_id:
            start = result.pop().start_date
        result.append(Segment(department_id, start, end))
    return result


async def employee_segments(db, employee, first, last):
    first = max(first, employment_day(employee.hire_date)) if employee.hire_date else first
    last = min(last, employment_day(employee.leave_date)) if employee.leave_date else last
    if first > last:
        return []
    loans = (await db.scalars(active_in(employee.id, first, last))).all()
    if not loans:
        return []
    movements = (await db.scalars(select(LifecycleEvent).where(
        LifecycleEvent.employee_id == employee.id, LifecycleEvent.action == 'transfer',
        LifecycleEvent.department_before.is_distinct_from(LifecycleEvent.department_after),
        LifecycleEvent.effective_date >= first, LifecycleEvent.effective_date <= last,
    ).order_by(LifecycleEvent.effective_date, LifecycleEvent.id))).all()
    return date_segments(first, last, loans, movements)


def department_segments(segments, department_id):
    selected = [segment for segment in segments if segment.department_id == department_id]
    if not selected:
        raise NotFound(MISSING)
    return selected


def attendance_date_scope(access, employee_id, work_date):
    if access.unrestricted:
        return true()
    loans = select(EmployeeSecondment.id).where(EmployeeSecondment.employee_id == employee_id,
        EmployeeSecondment.cancelled_at.is_(None), EmployeeSecondment.start_date <= work_date,
        EmployeeSecondment.end_date >= work_date)
    foreign = loans.where(EmployeeSecondment.host_department_id.not_in(access.departments))
    return or_(and_(~loans.exists(), employee_id.in_(access.employee_ids())),
               and_(loans.exists(), ~foreign.exists()))


def attendance_department(employee_id, work_date, home_department_id):
    borrowed = select(EmployeeSecondment.host_department_id).where(EmployeeSecondment.employee_id == employee_id,
        EmployeeSecondment.cancelled_at.is_(None), EmployeeSecondment.start_date <= work_date,
        EmployeeSecondment.end_date >= work_date).order_by(EmployeeSecondment.start_date.desc(),
        EmployeeSecondment.id.desc()).limit(1).scalar_subquery()
    return func.coalesce(borrowed, home_department_id)


async def require_attendance_dates(db, access, spans):
    """整批核对受影响日期，借入权限仅覆盖借调日。"""
    if not spans:
        return
    ids = {employee_id for employee_id, _, _ in spans}
    if access.unrestricted:
        await access.require_ids(db, ids)
        return
    first = min(start for _, start, _ in spans)
    last = max(end for _, _, end in spans)
    active = await db.scalars(select(EmployeeSecondment).where(EmployeeSecondment.employee_id.in_(ids),
        EmployeeSecondment.cancelled_at.is_(None), EmployeeSecondment.start_date <= last,
        EmployeeSecondment.end_date >= first).order_by(EmployeeSecondment.start_date, EmployeeSecondment.id))
    by_employee = {}
    for loan in active:
        by_employee.setdefault(loan.employee_id, []).append(loan)
    home = set()
    for employee_id, start, end in spans:
        cursor = start.toordinal()
        for loan in by_employee.get(employee_id, ()):
            if loan.start_date > end or loan.end_date < start:
                continue
            if loan.host_department_id not in access.departments:
                raise NotFound('所选日期含其他部门负责的考勤，请按本部门日期分开办理。')
            if loan.start_date.toordinal() > cursor:
                home.add(employee_id)
            cursor = max(cursor, loan.end_date.toordinal() + 1)
        if cursor <= end.toordinal():
            home.add(employee_id)
    await access.require_ids(db, home)


async def attendance_assignment(db, employee_id, work_date):
    active = (await db.scalars(active_in(employee_id, work_date, work_date).limit(2))).all()
    if len(active) > 1:
        raise needs_review('同一日期有多份借调，请由人事专员核对后重试。')
    return active[0] if active else None
