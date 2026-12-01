"""HR直接登记的未来离职，在最后工作日过后更新状态，保留登记人和原日期。"""
from datetime import datetime, time

from sqlalchemy import select
from app.core.employment_dates import SHANGHAI, employment_day
from app.models.hr import LifecycleEvent
from app.models.system import Employee
from app.services.hr_lifecycle import InvalidTransition, can_transition
from app.services.personnel_changes import record_change


async def plan_departure(db, emp, work_end, pay_end, *, reason, operator):
    if not can_transition(emp.status, 'resign'):
        raise InvalidTransition('当前员工状态不能再办理离职。')
    emp.leave_date = datetime.combine(work_end, time.min, SHANGHAI)
    emp.last_pay_date = pay_end
    db.add(LifecycleEvent(employee_id=emp.id, action='schedule_resign',
        status_before=emp.status, status_after=emp.status, effective_date=work_end,
        last_pay_date=pay_end, department_before=emp.department_id, department_after=emp.department_id,
        position_before=emp.position_id, position_after=emp.position_id,
        reason=reason, operated_by=operator))
    await db.flush()


async def apply_due_direct_departures(db, today, limit):
    from app.services.attendance_freshness import lock_sources
    # 每人只处理当前任职期间最新的一份经办安排，返聘不采用上次离职安排。
    latest = (select(LifecycleEvent.id).where(LifecycleEvent.employee_id == Employee.id,
              LifecycleEvent.action.in_(('schedule_resign', 'rehire', 'resign')))
              .order_by(LifecycleEvent.id.desc()).limit(1).correlate(Employee).scalar_subquery())
    query = (select(Employee, LifecycleEvent).join(LifecycleEvent, LifecycleEvent.id == latest)
             .where(Employee.status.in_(('active', 'probation')), LifecycleEvent.action == 'schedule_resign',
                    LifecycleEvent.effective_date < today, Employee.last_pay_date == LifecycleEvent.last_pay_date,
                    Employee.leave_date < datetime.combine(today, time.min, SHANGHAI))
             .order_by(Employee.id).limit(limit))
    if await db.scalar(query.with_only_columns(Employee.id).limit(1)) is None:
        return 0
    await lock_sources(db)
    rows = (await db.execute(query.with_for_update(of=Employee).execution_options(populate_existing=True))).all()
    count = 0
    for employee, plan in rows:
        if employment_day(employee.leave_date) == plan.effective_date:
            await record_change(db, employee, 'resign', effective_date=plan.effective_date,
                                reason=plan.reason, operated_by=plan.operated_by)
            count += 1
    return count
