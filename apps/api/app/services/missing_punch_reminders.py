"""按实际班次结束日提醒员工。只查考勤依据，不触发重算或修改日报。"""
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func, select, text

from app.core.employment_dates import employment_day
from app.models.attendance import AttendanceShift, PunchRecord, ShiftSchedule
from app.models.system import Employee
from app.services import actual_attendance_shifts, day_policies, day_policy_rules
from app.services.attendance_freshness import lock_sources
from app.services.attendance_locks import active as active_locks
from app.services.employment_cutoffs import account_expired, shanghai_today
from app.services.public_attendance_context import evaluate_version
from app.services.public_attendance_execution import context as public_context

BATCH_SIZE = 32


def reminder_date(day, shift, actual_end=None):
    work = [s.end_minute for s in shift.segments if s.kind == 'work']
    if work:
        end = max(work) if actual_end is None else max(max(work), actual_end)
        return day + timedelta(days=end // 1440 + 1)
    return None


async def check_ownership(db, employee, day, policies):
    for scene, method in [('schedule', 'schedule_day'), ('punch', 'provided_work_date')]:
        choice = day_policy_rules.choose(policies, employee, day, scene)
        if not choice or choice[1].action != 'enabled' or choice[0].snapshot['method'] != method:
            raise ValueError('跨夜排班或打卡归属待核对')
        await day_policies.references(db, choice[0].snapshot)


async def day_result(db, employee, day):
    key = (employee.id, day)
    values = await public_context(db, [employee.id], day, day)
    if key not in values:
        period = SimpleNamespace(employee_ids=[employee.id], start_date=day, end_date=day)
        values, _ = await evaluate_version(db, period, {}, keys={key}, closing_review=True)
    item = values[key]
    if item.get('error'):
        raise ValueError('当天的公出出勤方案待核对')
    return item['day']


def due_schedules(today, after_id):
    return (select(ShiftSchedule, AttendanceShift, Employee).select_from(ShiftSchedule)
            .join(AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id)
            .join(Employee, Employee.id == ShiftSchedule.employee_id)
            .where(ShiftSchedule.id > after_id,
                   ShiftSchedule.work_date.between(today - timedelta(days=3), today - timedelta(days=1)),
                   AttendanceShift.status == 'active', AttendanceShift.shift_kind != 'rest'))


async def check_batch(db, today, after_id, limit=BATCH_SIZE):
    from app.services.employee_reminders import add_employee_reminder

    # 与打卡导入和考勤锁定采用相同的加锁顺序，同批发送期间按最新资料判断。
    await lock_sources(db)
    rows = (await db.execute(due_schedules(today, after_id).order_by(ShiftSchedule.id).limit(limit))).all()
    if not rows:
        return after_id, 0, 0
    locks = await active_locks(db)
    shifts = await actual_attendance_shifts.for_schedule(db, {
        (emp.id, row.work_date): raw for row, raw, emp in rows})
    policies = None
    sent = pending = 0
    for row, _, employee in rows:
        day = row.work_date
        if (account_expired(employee, today=today)
                or employee.hire_date and employment_day(employee.hire_date) > day
                or employee.leave_date and employment_day(employee.leave_date) < day
                or any(employee.id in lock.employee_ids and lock.start_date <= day <= lock.end_date
                       for lock, _ in locks)):
            continue
        try:
            shift = shifts(employee.id, day)
            planned = reminder_date(day, shift)
            if planned is None or planned > today:
                continue
            result = await day_result(db, employee, day)
            if not (result['normal_missing_punch'] or result['public_missing_punch']):
                continue
            actual_end = result['normal_punch_bounds'][1]
            if shift.irregular and result['normal_selected_card_ids']:
                # 不定时班可能只剩一张下班卡，工时无法配对，实际下班日期仍可核对。
                actual_end = await db.scalar(select(func.max(PunchRecord.punch_minute)).where(
                    PunchRecord.id.in_(result['normal_selected_card_ids']), PunchRecord.employee_id == employee.id,
                    PunchRecord.work_date == day, PunchRecord.punch_type == 'punch_out', PunchRecord.effective()))
            due = reminder_date(day, shift, actual_end)
            if due != today:
                continue
            if shift.is_cross_day or due > day + timedelta(days=1):
                if policies is None:
                    policies = await day_policies.active(db)
                await check_ownership(db, employee, day, policies)
        except ValueError:
            # 有歧义时不通知员工补卡，稍后再按最新资料检查。
            pending += 1
            continue
        delivered = await add_employee_reminder(db, employee_id=employee.id, kind='missing_punch',
            source_key=day.isoformat(), remind_on=today,
            message=f'{day.month}月{day.day}日的排班还有缺卡，请在员工中心核对当天考勤并申请补卡。')
        sent += int(delivered)
    return rows[-1][0].id, sent, pending


async def process_due_missing_punches(factory, *, today=None):
    """数据库保留当天进度，重启后接着查；资料待核对时当天稍后再查。"""
    live = today is None
    today = today or shanghai_today()
    while not live or today == shanghai_today():
        async with factory.begin() as db:
            ready = await db.scalar(text("SELECT to_regclass('public.missing_punch_reminder_scan') IS NOT NULL"))
            if not ready:
                return
            await db.execute(text("""INSERT INTO missing_punch_reminder_scan
                (scan_date, last_id, pending) VALUES (:day, 0, false)
                ON CONFLICT (scan_date) DO NOTHING"""), {'day': today})
            cursor = (await db.execute(text("""SELECT last_id, finished,
                retry_at <= now() AS retry_due FROM missing_punch_reminder_scan
                WHERE scan_date=:day FOR UPDATE SKIP LOCKED"""), {'day': today})).first()
            if cursor is None:
                return
            if cursor.retry_due:
                # 只在约定的重试时间到达后，从头复核有歧义的资料。
                await db.execute(text("""UPDATE missing_punch_reminder_scan
                    SET last_id=0, pending=false, retry_at=NULL, finished=false WHERE scan_date=:day"""),
                    {'day': today})
                continue
            if cursor.finished:
                # 当日首轮结束，或正在等待歧义资料重试时，均可立即接着查新增排班。
                # 没有新增排班时不占用考勤资料锁，也不再计算已查过的人员。
                additional = await db.scalar(select(due_schedules(today, cursor.last_id).exists()))
                if not additional:
                    return
            next_id, _, pending = await check_batch(db, today, cursor.last_id)
            if next_id != cursor.last_id:
                await db.execute(text("""UPDATE missing_punch_reminder_scan SET last_id=:last,
                    pending=pending OR :pending, finished=false WHERE scan_date=:day"""),
                    {'last': next_id, 'pending': bool(pending), 'day': today})
                continue
            await db.execute(text("""UPDATE missing_punch_reminder_scan SET finished=true,
                retry_at=COALESCE(retry_at, CASE WHEN pending THEN now() + interval '1 hour' END), pending=false
                WHERE scan_date=:day"""), {'day': today})
            return
