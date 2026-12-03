"""既有排班变更：明确启用指定员工和日期，最终批准时复核原班和考勤锁。"""
from datetime import date

from sqlalchemy import select, tuple_

from app.api.auth import ApiError
from app.models.approval import FlowActionLog
from app.models.attendance import AttendanceShift, ShiftSchedule
from app.models.schedule_change import ScheduleChangeEvent, ScheduleChangeRequest, ScheduleChangeVersion
from app.services.attendance_freshness import lock_sources
from app.services.rule_versions import digest
from app.services.shift_definition import require_assignable


def conflict(message):
    return ApiError('SCHEDULE_CHANGE_CONFLICT', message, 409)


def validate_version(row):
    expected = row.snapshot
    if (not isinstance(expected, dict) or expected.get('approval_enabled') is not True
            or expected.get('source_id') != row.source_id or expected.get('employee_ids') != row.employee_ids
            or expected.get('start_date') != str(row.start_date) or expected.get('end_date') != str(row.end_date)
            or not isinstance(row.employee_ids, list) or not row.employee_ids
            or any(type(eid) is not int or eid < 1 for eid in row.employee_ids)
            or row.end_date < row.start_date or digest(expected) != row.digest):
        raise conflict('排班审批设置无法核对，请联系考勤管理员。')
    employee_choice_ids(row)


def employee_choice_ids(version):
    selected = version.snapshot.get('employee_choice_shift_ids', [])
    if not isinstance(selected, list) or any(type(shift_id) is not int or shift_id < 1 for shift_id in selected):
        raise conflict('员工备选班次需要核对，请联系考勤管理员。')
    if len(set(selected)) != len(selected):
        raise conflict('员工备选班次存在重复，请联系考勤管理员。')
    return frozenset(selected)


def require_employee_choice(version, shift_id):
    if shift_id not in employee_choice_ids(version):
        raise conflict('请从考勤管理员在此日期指定的备选班次中选择。')


async def employee_shift_options(db, shift_ids=None):
    query = select(AttendanceShift).where(AttendanceShift.status == 'active').order_by(AttendanceShift.code)
    if shift_ids is not None:
        if not shift_ids:
            return []
        query = query.where(AttendanceShift.id.in_(shift_ids))
    options = []
    for shift in await db.scalars(query):
        try:
            require_assignable([shift])
        except ValueError:
            continue
        options.append(shift)
    return options


async def active_versions(db, start, end):
    latest = (select(ScheduleChangeEvent.id).where(ScheduleChangeEvent.version_id == ScheduleChangeVersion.id)
              .order_by(ScheduleChangeEvent.id.desc()).limit(1).correlate(ScheduleChangeVersion).scalar_subquery())
    rows = (await db.execute(select(ScheduleChangeVersion, ScheduleChangeEvent.id)
            .join(ScheduleChangeEvent, ScheduleChangeEvent.id == latest)
            .where(ScheduleChangeVersion.start_date <= end, ScheduleChangeVersion.end_date >= start,
                   ScheduleChangeEvent.action == 'enabled'))).all()
    result = []
    for version, event_id in rows:
        validate_version(version)
        result.append((version, event_id, frozenset(version.employee_ids)))
    return result


def matching_version(versions, employee_id, day):
    found = [(v, event) for v, event, people in versions if v.start_date <= day <= v.end_date and employee_id in people]
    if len(found) > 1:
        raise conflict('这名员工当天有多份启用的排班审批设置，请联系考勤管理员。')
    return found[0] if found else None


async def guard_direct_changes(db, changes):
    if not changes:
        return set()
    dates = [day for _, day in changes]
    versions = await active_versions(db, min(dates), max(dates))
    applicable = [key for key in changes if matching_version(versions, *key)]
    unchanged = set()
    # 大批循环排班以小批次核对，避免超出数据库单次传参限制。
    for start in range(0, len(applicable), 1000):
        batch = applicable[start:start + 1000]
        rows = await db.execute(select(ShiftSchedule.employee_id, ShiftSchedule.work_date, ShiftSchedule.shift_id)
            .where(tuple_(ShiftSchedule.employee_id, ShiftSchedule.work_date).in_(batch)))
        for employee_id, day, old_shift in rows:
            if changes[employee_id, day] != old_shift:
                raise conflict(f'{day} 的已有排班需要审批。请在排班表中选择员工并申请调班，整批改动尚未保存。')
            unchanged.add((employee_id, day))
    return unchanged


async def checked_basis(db, employee_id, day, expected_shift_id, new_shift_id):
    await lock_sources(db)
    version = matching_version(await active_versions(db, day, day), employee_id, day)
    if version is None:
        raise conflict('这名员工当天未启用排班变更审批，请刷新排班表后核对。')
    schedule = await db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id == employee_id,
        ShiftSchedule.work_date == day).with_for_update().execution_options(populate_existing=True))
    if not schedule or schedule.shift_id != expected_shift_id:
        raise conflict('原排班已变化，请刷新排班表，核对后重新申请。')
    if new_shift_id == expected_shift_id:
        raise conflict('原班次和新班次相同，请重新选择。')
    shifts = {s.id: s for s in await db.scalars(select(AttendanceShift)
        .where(AttendanceShift.id.in_([expected_shift_id,new_shift_id])).order_by(AttendanceShift.id)
        .with_for_update(read=True).execution_options(populate_existing=True))}
    if len(shifts) != 2:
        raise conflict('班次已变化，请刷新排班表后核对。')
    try:
        require_assignable([shifts[new_shift_id]])
    except ValueError as exc:
        raise conflict(str(exc)) from None
    # 全部班次资料都按实际保存值核对，包括跨夜、固定休息和弹性设置。
    basis = [[str(getattr(shifts[sid], c.name)) for c in AttendanceShift.__table__.columns]
             for sid in (expected_shift_id,new_shift_id)]
    return version, shifts, digest([schedule.id, schedule.shift_id, str(schedule.updated_at), basis])


async def complete(db, inst):
    change = await db.get(ScheduleChangeRequest, inst.id, with_for_update=True)
    if not change or inst.status != 'pending' or change.applied:
        raise conflict('这份调班申请的办理记录无法核对，请刷新后重试。')
    if not await db.scalar(select(FlowActionLog.id).where(FlowActionLog.instance_id == inst.id,
                                                          FlowActionLog.action == 'approve').limit(1)):
        raise conflict('调班需由审批人确认，请流程管理员设置人工审批步骤后再提交。')
    version, _, basis = await checked_basis(db, change.employee_id, change.work_date,
                                                 change.old_shift_id, change.new_shift_id)
    from app.services.secondment import attendance_assignment
    linked = (inst.form_snapshot or {}).get('_secondment_schedule')
    assignment = await attendance_assignment(db, change.employee_id, change.work_date)
    registered = linked.get('secondment_id') if isinstance(linked, dict) else None
    if registered != (assignment.id if assignment is not None else None):
        raise conflict('借调登记已变化。请保留原班次，由考勤管理员重新核对后办理。')
    if isinstance(linked, dict) and linked.get('own_request') is True:
        require_employee_choice(version[0], change.new_shift_id)
    if (version[0].id != change.version_id or version[1] != change.activation_id or basis != change.basis_digest):
        raise conflict('原排班、班次或审批设置已有变化。请驳回给提交人，重新核对后申请。')
    from app.services.schedule_assignments import AssignItem, save_assignments
    week, period = await save_assignments(db, [AssignItem(employee_id=change.employee_id, work_date=change.work_date,
                                            shift_id=change.new_shift_id)], approval_instance=inst.id)
    change.applied = True
    from app.services.schedule_hours_limit import warning_text
    return warning_text(week + period)
