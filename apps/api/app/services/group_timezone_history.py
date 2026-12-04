"""时区以班次起始排班日为准；历史查询只查管理员明确登记的记录。"""
from datetime import date, timedelta

from sqlalchemy import func, select

from app.api.auth import ApiError
from app.api.deps import NotFound
from app.core.employment_dates import employment_day
from app.core.login_access import current_login
from app.models.attendance import AttendanceGroup
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.services import attendance_locks
from app.services.attendance_freshness import lock_employees, lock_sources
from app.services.employee_access import employee_access
from app.services.employment_cutoffs import workday_allowed
from app.services.schedule_group_defaults import group_rank, group_scope
from app.services.secondment import ensure_payroll_open
from app.services.settings_access import MESSAGE, require_settings_access


def timezone_conflict(message):
    return ApiError('GROUP_TIMEZONE_CONFLICT', message, 409)


async def timezone_record_for_schedule(db, employee_id: int, schedule_date: date) -> AttendanceGroupTimezoneHistory | None:
    record = AttendanceGroupTimezoneHistory
    return await db.scalar(select(record).where(
        record.employee_id == employee_id, record.effective_date <= schedule_date,
    ).order_by(record.effective_date.desc()).limit(1))


def scope_snapshot(group, employee, scope):
    values, positions = scope
    return {
        'employee_id': employee.id,
        'employee_department_id': employee.department_id,
        'employee_position_id': employee.position_id,
        'scope_type': group.scope_type,
        'scope_relation': group.scope_relation,
        'scope_values': sorted(values),
        'position_ids': sorted(positions),
    }


async def stage_timezone_records(db, request, principal, group_id, employee_ids, effective_date, expected_timezone):
    from app.core.attendance_timezones import AttendanceTimezoneError, parse_timezone

    ids = set(employee_ids)
    if len(ids) != len(employee_ids):
        raise timezone_conflict('员工名单有重复，请核对后再保存。')
    await lock_sources(db)
    await current_login(request, db)
    access = await employee_access(db, principal)
    await access.require_ids(db, ids, MESSAGE)
    lock_ids = ids | ({principal.employee_id} if principal.employee_id else set())
    employees = {person.id: person for person in await lock_employees(db, lock_ids, no_key=True)}
    await current_login(request, db)
    access = await employee_access(db, principal)
    await access.require_ids(db, ids, MESSAGE)
    try:
        expected_key = parse_timezone(expected_timezone).key
    except AttendanceTimezoneError as error:
        raise timezone_conflict('分组时区无法核对，请先读取有效的地区时区。') from error

    model = AttendanceGroupTimezoneHistory
    existing = {item.employee_id: item for item in await db.scalars(select(model).where(
        model.employee_id.in_(ids), model.effective_date == effective_date,
    ))}
    if any(row.group_id != group_id or row.timezone != expected_key for row in existing.values()):
        raise timezone_conflict('所选员工在这个排班日已有其他时区登记，请核对生效记录后再办理。')
    missing = ids - existing.keys()
    if not missing:
        return [existing[eid] for eid in sorted(ids)], None

    group = await db.get(AttendanceGroup, group_id, populate_existing=True)
    if group is None or group.status != 'active':
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, group)
    if group.timezone != expected_timezone:
        raise timezone_conflict('排班分组的时区已变化，请重新读取分组后再保存。')
    try:
        timezone = parse_timezone(group.timezone).key
        scope = group_scope(group)
    except ValueError as error:
        raise timezone_conflict('排班分组的地区时区或人员范围无法核对，请先检查分组设置。') from error

    next_dates = dict((await db.execute(select(model.employee_id, func.min(model.effective_date)).where(
        model.employee_id.in_(missing), model.effective_date > effective_date,
    ).group_by(model.employee_id))).all())
    for employee_id in sorted(missing):
        employee = employees[employee_id]
        if group_rank(group, employee, scope) == 0:
            raise timezone_conflict('所选员工不在这个排班分组的适用范围，请核对员工及分组。')
        try:
            hired = employee.hire_date is None or employment_day(employee.hire_date) <= effective_date
            working = workday_allowed(employee, effective_date)
        except ValueError as error:
            raise timezone_conflict('所选员工的工作日期无法核对，请先检查员工档案。') from error
        if not hired or not working or employee.status not in ('active', 'probation'):
            raise timezone_conflict('请选择员工在职期间的实际排班日。')
        following = next_dates.get(employee_id)
        last = following - timedelta(days=1) if following else date.max
        # 当天是班次的起始排班日，不把新时区追溯至此前开班的夜班。
        await attendance_locks.protect(db, [employee_id], effective_date, last)
        await ensure_payroll_open(db, employee_id, effective_date, last, conflict=timezone_conflict,
                                  overlap_message='时区生效范围涉及已锁定工资，请由薪资专员核对原记录。')
        existing[employee_id] = model(employee_id=employee_id, group_id=group.id, group_name=group.name,
            timezone=timezone, effective_date=effective_date, scope_snapshot=scope_snapshot(group, employee, scope),
            created_by=principal.user_id)

    db.add_all([existing[eid] for eid in sorted(missing)])
    return [existing[eid] for eid in sorted(ids)], group
