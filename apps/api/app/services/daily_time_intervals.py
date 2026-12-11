"""已登记时区的普通日报：班内真实经过时长，不推断加班或复杂覆盖。"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from uuid import UUID

from app.core.attendance_timezones import AttendanceTimezoneError, aware_to_utc, local_to_utc, parse_timezone
from app.services.leave_work_minutes import work_intervals
from app.services.makeup_time import SOURCE


POLICY = 'daily-elapsed-time-v1'
PUNCH_TIME_FIELDS = ('occurred_at', 'group_timezone_history_id', 'source_time_policy_id',
                     'source_time_raw', 'source_utc_offset_minutes', 'local_timezone')


def punch_time_token(record):
    values = [getattr(record, name, None) for name in PUNCH_TIME_FIELDS]
    return [POLICY, record.id, *values] if any(value is not None for value in values) else None


def history_token(record):
    return ['group-timezone-v1', record.id, record.group_id, record.timezone,
            record.effective_date.isoformat()]


async def history_records(db, employee_ids, start, end):
    """一次读取本批历史；计算和输入摘要共用同一按生效日取记录的结果。"""
    if not employee_ids or end < start:
        return {}
    from sqlalchemy import select
    from app.models.group_timezone_history import AttendanceGroupTimezoneHistory as History
    rows = (await db.scalars(select(History).where(History.employee_id.in_(employee_ids),
        History.effective_date <= end).order_by(History.employee_id, History.effective_date)
        .execution_options(populate_existing=True))).all()
    by_employee = {}
    for row in rows:
        by_employee.setdefault(row.employee_id, []).append(row)
    records = {}
    for eid, versions in by_employee.items():
        index = 0
        current = None
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            while index < len(versions) and versions[index].effective_date <= day:
                current = versions[index]
                index += 1
            if current is not None:
                records[eid, day] = current
    return records


async def history_tokens(db, employee_ids, start, end):
    return {key: history_token(row) for key, row in
            (await history_records(db, employee_ids, start, end)).items()}


@dataclass(frozen=True)
class DailyTimeContext:
    history_id: int
    local_timezone: str
    history_basis: tuple
    records: dict


def context_for_day(history, records, work_date):
    """没有登记且全是旧卡时返回 None；任何新依据不得回退旧算法。"""
    if history is None:
        if any(punch_time_token(row) is not None for row in records):
            raise AttendanceTimezoneError('新打卡缺少该排班日的时区生效记录，请由考勤管理员核对。')
        return None
    if history.effective_date > work_date:
        raise AttendanceTimezoneError('时区尚未在这个排班日生效，请由考勤管理员核对。')
    if any(getattr(row, 'source_system', None) == SOURCE and punch_time_token(row) is None for row in records):
        raise AttendanceTimezoneError('这张旧审批补卡没有当时核对的时区和时刻。请由考勤管理员保留原审批并核对补卡撤销及员工重新申请。')
    zone = parse_timezone(history.timezone).tzinfo
    data = {}
    for row in records:
        approval = getattr(row, 'source_system', None) == SOURCE
        policy_id = getattr(row, 'source_time_policy_id', None)
        if approval:
            try:
                UUID(row.external_id.removesuffix(':out'))
            except (ValueError, TypeError, AttributeError):
                raise AttendanceTimezoneError('审批补卡来源无法核对，请由考勤管理员核对原申请。') from None
            valid_source = row.manually_corrected and row.import_batch_id is None and policy_id is None
        else:
            valid_source = type(policy_id) is int and policy_id > 0
        if (getattr(row, 'group_timezone_history_id', None) != history.id
                or getattr(row, 'local_timezone', None) != history.timezone
                or not valid_source
                or not isinstance(getattr(row, 'source_time_raw', None), str)
                or not row.source_time_raw.strip()
                or type(getattr(row, 'source_utc_offset_minutes', None)) is not int
                or not -1440 < row.source_utc_offset_minutes < 1440):
            raise AttendanceTimezoneError('当天打卡的新旧时间依据不完整或时区记录不一致，请由考勤管理员核对。')
        instant = aware_to_utc(getattr(row, 'occurred_at', None))
        zoned = instant.astimezone(zone)
        local = zoned.replace(tzinfo=None)
        if approval and (local.isoformat(timespec='minutes') != row.source_time_raw
                         or zoned.utcoffset() != timedelta(minutes=row.source_utc_offset_minutes)):
            raise AttendanceTimezoneError('审批补卡的当地时间或时差与实际时刻不一致，请核对原申请。')
        local_days = (local.date() - work_date).days
        wall_minute = local_days * 1440 + local.hour * 60 + local.minute
        if local_days not in (0, 1) or wall_minute != row.punch_minute:
            raise AttendanceTimezoneError('实际打卡时刻与所报当地日期时间不一致，请核对原始打卡。')
        if row.id in data or row.work_date != work_date or row.employee_id != history.employee_id:
            raise AttendanceTimezoneError('打卡记录重复或排班日期不一致，请由考勤管理员核对。')
        data[row.id] = (instant, policy_id, row.source_utc_offset_minutes)
    return DailyTimeContext(history.id, history.timezone, tuple(history_token(history)), data)


def merge(intervals):
    result = []
    for start, end in sorted((aware_to_utc(a), aware_to_utc(b)) for a, b in intervals):
        if end <= start:
            raise AttendanceTimezoneError('实际时段的先后顺序无法核对，请检查原始时间。')
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def intersect(left, right):
    left, right = merge(left), merge(right)
    return merge((max(a, x), min(b, y)) for a, b in left for x, y in right
                 if max(a, x) < min(b, y))


def scheduled_utc_intervals(work_date, shift, local_timezone):
    """原净工作段已扣固定休息；每个边界单独严格核对，不重复扣休息。"""
    anchor = datetime.combine(work_date, time())
    return merge((local_to_utc(anchor + timedelta(minutes=a), local_timezone),
                  local_to_utc(anchor + timedelta(minutes=b), local_timezone))
                 for a, b in work_intervals(shift))


def require_supported(shift, *, leave_minutes=0, leave_intervals=(), blockers=(), verified_leave=None):
    if shift is None:
        raise AttendanceTimezoneError('请先核对员工当天的排班，再计算时区日报。')
    if blockers or ((leave_minutes or list(leave_intervals)) and verified_leave is None):
        raise AttendanceTimezoneError('当天含请假、公出、豁免或加班规则，时区组合尚待核对，本次保留原考勤。')


def subtract(left, right):
    parts = merge(left)
    for x, y in merge(right):
        remaining = []
        for a, b in parts:
            if y <= a or x >= b:
                remaining.append((a, b))
            else:
                if a < x: remaining.append((a, x))
                if y < b: remaining.append((y, b))
        parts = remaining
    return parts


def apply_normal_time(result, *, work_date, shift, rows, context, verified_leave=None):
    planned = scheduled_utc_intervals(work_date, shift, context.local_timezone)
    eligible = subtract(planned, verified_leave.utc_intervals) if verified_leave is not None else planned
    selected = {}
    for row in rows:
        if row.record_id not in context.records or row.punch_type not in ('punch_in', 'punch_out'):
            raise AttendanceTimezoneError('选出的打卡缺少真实时间依据，请由考勤管理员核对。')
        selected.setdefault(row.punch_type, []).append(row)
    if not shift.irregular and shift.punch_required and any(len({context.records[row.record_id][0] for row in side}) > 1 for side in selected.values()):
        raise AttendanceTimezoneError('同一侧仍有多张打卡，实际先后次序需要核对，本次保留原考勤。')
    accepted = []
    if not shift.punch_required:
        accepted = eligible
    elif shift.irregular:
        from app.services.irregular_attendance import actual_pairs
        spans, missing = actual_pairs(rows, context)
        anchor = datetime.combine(work_date, time())
        rests = [(local_to_utc(anchor + timedelta(minutes=part.start_minute), context.local_timezone),
                  local_to_utc(anchor + timedelta(minutes=part.end_minute), context.local_timezone))
                 for part in shift.segments if part.kind == 'rest']
        if verified_leave is not None:
            rests.extend(verified_leave.utc_intervals)
        accepted = subtract(spans, rests)
        result.missing_punch = missing
        result.exception_flags = ['missing_punch'] if missing else []
    elif {'punch_in', 'punch_out'} <= selected.keys():
        start = context.records[selected['punch_in'][0].record_id][0]
        end = context.records[selected['punch_out'][0].record_id][0]
        if end <= start:
            raise AttendanceTimezoneError('上班和下班的实际先后顺序无法核对，请检查原始打卡。')
        accepted = intersect(eligible, [(start, end)])
    duration = sum((end - start for start, end in accepted), timedelta())
    result.standard_minutes = shift.work_minutes
    result.actual_minutes = duration // timedelta(minutes=1)
    result.workday_ot_minutes = result.restday_ot_minutes = result.holiday_ot_minutes = 0
    result.absent = False
    result.exception_flags = [flag for flag in result.exception_flags if flag != 'absent']
    if not eligible or not shift.punch_required:
        result.missing_punch = False
        result.late_minutes = result.early_minutes = 0
        result.actual_late_minutes = result.actual_early_leave_minutes = None
        result.exception_flags = [flag for flag in result.exception_flags if flag not in ('missing_punch', 'late', 'early')]
    result.normal_time_basis = dict(policy=POLICY, local_timezone=context.local_timezone,
        attendance_source='paired_punches' if shift.punch_required else 'schedule',
        group_timezone_history_id=context.history_id, timezone_history=list(context.history_basis),
        standard_minutes=shift.work_minutes, actual_minutes=result.actual_minutes,
        planned_utc_intervals=[[a.isoformat(), b.isoformat()] for a, b in planned],
        accepted_utc_intervals=[[a.isoformat(), b.isoformat()] for a, b in accepted],
        selected_punches=[dict(record_id=row.record_id, side=row.punch_type,
            occurred_at=context.records[row.record_id][0].isoformat(),
            source_time_policy_id=context.records[row.record_id][1],
            source_utc_offset_minutes=context.records[row.record_id][2],
            **({'time_source': SOURCE} if row.source_system == SOURCE else {})) for row in rows])
    if verified_leave is not None and verified_leave.source_basis is not None:
        result.normal_time_basis.update(approved_leave_basis=verified_leave.source_basis,
            approved_leave_utc_intervals=[[a.isoformat(), b.isoformat()] for a, b in verified_leave.utc_intervals],
            required_utc_intervals=[[a.isoformat(), b.isoformat()] for a, b in eligible])
    return result
