"""所有受保护写入均先使用考勤资料事务锁；锁定员工采用保存时的名单。"""
from datetime import date
from sqlalchemy import select, func
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.system import Employee
from app.api.auth import ApiError


async def active(db):
    rows = (await db.scalars(select(AttendanceLock).order_by(AttendanceLock.id))).all()
    events = (await db.scalars(select(AttendanceLockEvent).order_by(AttendanceLockEvent.id))).all()
    latest = {event.lock_id: event for event in events}
    return [(row, latest[row.id]) for row in rows
            if row.id in latest and latest[row.id].action == 'locked']


async def stage_lock(db, *, name, start, end, employee_ids, reason, actor_id):
    """在调用方事务中登记原有锁定与操作记录。"""
    for row, _ in await active(db):
        if set(employee_ids).intersection(row.employee_ids) and start <= row.end_date and end >= row.start_date:
            raise ApiError('ATTENDANCE_LOCK_OVERLAP', '选定员工的日期已有锁定，请核对现有记录；本次未保存', 409)
    row = AttendanceLock(name=name, start_date=start, end_date=end, employee_ids=employee_ids,
                         created_by=actor_id, reason=reason)
    db.add(row)
    await db.flush()
    event = AttendanceLockEvent(lock_id=row.id, action='locked', actor_id=actor_id, reason=reason)
    db.add(event)
    return row, event


async def _reject(db, row, detail=''):
    message = f'考勤期间「{row.name}」（{row.start_date} 至 {row.end_date}）已锁定，本次修改未保存。请联系考勤管理员核对。确需修改时，由考勤管理员填写原因并解锁，再重新办理。'
    if detail:
        message = detail + '。' + message
    await db.rollback()
    raise ApiError('ATTENDANCE_PERIOD_LOCKED', message, 409)


async def recalculation_exclusions(db, employee_ids, start, end):
    """任何一天相交即跳过该员工本次全部日期；事务锁持有至重算提交。"""
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    ids = set(employee_ids)
    excluded = {}
    for row, _ in await active(db):
        if start <= row.end_date and end >= row.start_date:
            for eid in ids.intersection(row.employee_ids):
                excluded.setdefault(eid, []).append(dict(
                    start_date=str(row.start_date), end_date=str(row.end_date),
                    reason='该期间已锁定，保留原考勤结果'))
    return excluded


async def protect(db, employee_ids, start, end, *, neighbors=False):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    ids = set(employee_ids)
    locks = [(row, event) for row, event in await active(db) if ids.intersection(row.employee_ids)]
    if not locks:
        return
    from app.services import day_policies, day_policy_rules
    policies = await day_policies.active(db) if neighbors else []
    employees = {e.id: e for e in (await db.scalars(
        select(Employee).where(Employee.id.in_(ids)))).all()}
    for row, _ in locks:
        hit = start <= row.end_date and end >= row.start_date
        if not hit and neighbors and start.toordinal() <= row.end_date.toordinal() + 1 and end.toordinal() >= row.start_date.toordinal() - 1:
            for eid in ids.intersection(row.employee_ids):
                for day in (date.fromordinal(max(date.min.toordinal(), start.toordinal()-1)),
                            date.fromordinal(min(date.max.toordinal(), end.toordinal()+1))):
                    if row.start_date <= day <= row.end_date:
                        for scene in ('schedule', 'punch', 'leave_attendance', 'overtime_approval', 'exempt'):
                            try:
                                if day_policy_rules.choose(policies, employees[eid], day, scene):
                                    hit = True
                            except (ValueError, KeyError, TypeError):
                                hit = True
        if hit:
            await _reject(db, row)


async def protect_leave(db, row):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    previous_date = date.fromordinal(max(date.min.toordinal(), row.start_date.toordinal()-1))
    relevant = [locked for locked, _ in await active(db)
                if row.employee_id in locked.employee_ids and locked.start_date <= row.end_date
                and locked.end_date >= previous_date]
    if not relevant:
        return
    from app.models.attendance import AttendanceShift, ShiftSchedule
    start = row.start_date
    previous = date.fromordinal(max(date.min.toordinal(), start.toordinal()-1))
    shift = await db.scalar(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id == row.employee_id, ShiftSchedule.work_date == previous))
    previous_lock = next((locked for locked in relevant
                          if locked.start_date <= previous <= locked.end_date), None)
    if previous_lock:
        if shift is None:
            await _reject(db, previous_lock, '前一日排班资料缺失，无法确认跨夜请假的影响')
        from app.services.actual_attendance_shifts import leave_hits_previous_shift
        try:
            affected = await leave_hits_previous_shift(db, row, previous, shift)
        except (ValueError, TypeError, KeyError):
            await _reject(db, previous_lock, '前一日班次资料无法核对，已暂停本次请假变更')
        if affected:
            start = previous
    end = date.fromordinal(max(date.min.toordinal(), row.end_date.toordinal()-1)) if row.end_minute == 0 else row.end_date
    await protect(db, [row.employee_id], start, max(start, end), neighbors=True)


async def protect_shift(db, shift_id):
    from app.models.attendance import ShiftSchedule
    rows = (await db.scalars(select(ShiftSchedule).where(ShiftSchedule.shift_id == shift_id))).all()
    for row in rows:
        await protect(db, [row.employee_id], row.work_date, row.work_date, neighbors=True)


async def protect_policy(db, snapshot, start, end):
    from app.services.day_policy_rules import match
    ids = {eid for row, _ in await active(db) for eid in row.employee_ids}
    if not ids:
        return
    employees = (await db.scalars(select(Employee).where(Employee.id.in_(ids)))).all()
    await protect(db, [emp.id for emp in employees if match(snapshot, emp)], start, end, neighbors=True)


async def protect_overtime(db, row):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    relevant = [locked for locked, _ in await active(db)
                if row.employee_id in locked.employee_ids and
                locked.start_date.toordinal() <= row.end_date.toordinal()+1 and
                locked.end_date.toordinal() >= row.start_date.toordinal()-1]
    if not relevant:
        return
    from app.services import day_policies, day_policy_rules
    employee = await db.get(Employee, row.employee_id)
    try:
        chosen = day_policy_rules.choose(await day_policies.active(db), employee, row.start_date, 'overtime_approval')
    except (ValueError, TypeError, KeyError):
        await _reject(db, relevant[0], '加班归属资料无法核对，已暂停本次加班变更')
    end = row.start_date if chosen and chosen[0].snapshot['method'] == 'start_day' else row.end_date
    await protect(db, [row.employee_id], row.start_date, end, neighbors=True)


async def employee_periods(db, employee_id, start, end):
    """员工仅看本人有效锁定的日期；保留月界相邻一天供跨夜核对。"""
    first = date.fromordinal(max(date.min.toordinal(), start.toordinal()-1))
    last = date.fromordinal(min(date.max.toordinal(), end.toordinal()+1))
    latest = select(AttendanceLockEvent.lock_id, func.max(AttendanceLockEvent.id).label('event_id')).group_by(
        AttendanceLockEvent.lock_id).subquery()
    rows = (await db.scalars(select(AttendanceLock).join(latest, latest.c.lock_id == AttendanceLock.id).join(
        AttendanceLockEvent, AttendanceLockEvent.id == latest.c.event_id).where(
        AttendanceLockEvent.action == 'locked', AttendanceLock.start_date <= last,
        AttendanceLock.end_date >= first).order_by(AttendanceLock.start_date, AttendanceLock.end_date))).all()
    return [dict(start_date=str(row.start_date), end_date=str(row.end_date))
            for row in rows if employee_id in row.employee_ids]
