"""按申请归属日选用已启用的加班规则，按整周、整月核对员工的加班占用。"""
from calendar import monthrange
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func, select

from app.models.attendance import AttendanceShift, ShiftSchedule
from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent
from app.services import overtime_cap_preview, overtime_cap_rules, overtime_execution
from app.services.overtime_completion import interval
from app.services.rule_versions import digest
from app.services.schedule_overtime_rest import attributed_day


def windows(day, snapshot):
    week = day - timedelta(days=day.weekday())
    month = day.replace(day=1)
    if snapshot['max_minutes_per_week']:
        yield '本周', week, week + timedelta(days=6), snapshot['max_minutes_per_week']
    if snapshot['max_minutes_per_month']:
        yield '本月', month, day.replace(day=monthrange(day.year, day.month)[1]), snapshot['max_minutes_per_month']


async def check(db, employee, detail, exclude_instance_id):
    start, end, first, last = interval(detail)
    latest = (select(func.max(OvertimeExecutionEvent.id))
              .where(OvertimeExecutionEvent.version_id == AttendanceRuleVersion.id)
              .correlate(AttendanceRuleVersion).scalar_subquery())
    versions = (await db.execute(
        select(AttendanceRuleVersion, OvertimeExecutionEvent)
        .join(OvertimeExecutionEvent, OvertimeExecutionEvent.id == latest)
        .where(AttendanceRuleVersion.effective_from <= end, AttendanceRuleVersion.effective_to >= start)
        .execution_options(populate_existing=True)
    )).all()
    candidates = [(rule, event) for rule, event in versions
                  if (rule.snapshot.get('max_minutes_per_week') or rule.snapshot.get('max_minutes_per_month'))
                  and (overtime_execution.matches(rule, employee.id, start)
                       or overtime_execution.matches(rule, employee.id, end))]
    if not candidates:
        return []
    day = await attributed_day(db, SimpleNamespace(start_date=start, end_date=end, employee_id=employee.id))
    candidates = [(rule, event) for rule, event in candidates if overtime_execution.matches(rule, employee.id, day)]
    if not candidates:
        return []
    from app.api.attendance_schedule import load_day_type_map
    shift = await db.scalar(select(AttendanceShift).join(ShiftSchedule, ShiftSchedule.shift_id == AttendanceShift.id)
                            .where(ShiftSchedule.employee_id == employee.id, ShiftSchedule.work_date == day,
                                   AttendanceShift.status == 'active'))
    if shift is None:
        raise ValueError(f'{day} 没有有效排班，无法核对加班上限，请联系考勤管理员补齐排班。')
    day_type = (await load_day_type_map(db, day, day))[day]
    if shift.shift_kind == 'rest' and day_type != 'holiday':
        day_type = 'rest'
    scene = {'work': 'workday', 'rest': 'restday', 'holiday': 'holiday'}[day_type]
    matched = [(rule, event) for rule, event in candidates if rule.snapshot['rule_type'] == scene]
    if not matched:
        return []
    if len(matched) != 1 or matched[0][1].action != 'enabled':
        raise ValueError('这一天的加班上限方案已暂停或有重复，请联系考勤管理员核对。')
    rule, event = matched[0]
    overtime_execution.supported(rule)
    candidate = dict(employee_id=employee.id, day=day,
                     intervals=overtime_cap_rules.absolute(start, [[first, (end-start).days * 1440 + last]]))
    checks = []
    for name, since, until, limit in windows(day, rule.snapshot):
        report = await overtime_cap_preview.evaluate(
            db, {employee.id: employee}, since, until, limit, candidate=candidate,
            exclude_instance_ids=() if exclude_instance_id is None else (exclude_instance_id,))
        item = report['items'][0]
        total = item['total_minutes']
        if total is None:
            raise ValueError(f'{name}（{since} 至 {until}）的加班还需核对。{item["issues"][0]}。请联系考勤管理员。')
        if total > limit:
            raise ValueError(f'{name}（{since} 至 {until}）合计加班 {total} 分钟，超过上限 {limit} 分钟。请缩短申请时段。')
        checks.append(dict(version_id=rule.id, event_id=event.id, digest=rule.digest, attribution_date=str(day),
                           start_date=str(since), end_date=str(until), threshold_minutes=limit, total_minutes=total,
                           checked_at=report['as_of'], input_digest=digest(report)))
    return checks
