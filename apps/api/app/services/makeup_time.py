"""用员工明确申报的当地钟点与排班时区，生成审批补卡的实际时刻。"""
from datetime import datetime, time, timedelta, timezone

from app.core.attendance_timezones import AttendanceTimezoneError, local_utc_candidates, parse_timezone


SOURCE = 'makeup_approval'
TIME_FIELDS = ('occurred_at', 'source_time_raw', 'group_timezone_history_id',
               'source_utc_offset_minutes', 'local_timezone')


def candidates(history, actual_date, clock):
    wall = datetime.combine(actual_date, time()) + timedelta(minutes=clock)
    zone = parse_timezone(history.timezone)
    return [instant.astimezone(zone.tzinfo) for instant in local_utc_candidates(wall, zone)]


def snapshot(history, actual_date, clock, occurrence):
    if history is None:
        if occurrence:
            raise AttendanceTimezoneError('这天没有已确认的排班时区，请由考勤管理员核对后再选重复时刻。')
        return None
    options = candidates(history, actual_date, clock)
    if not options:
        raise AttendanceTimezoneError('当地时钟调整时跳过了这个时刻，请修正实际打卡日期或时间。')
    if len(options) == 2 and occurrence is None:
        raise AttendanceTimezoneError('当地这个钟点出现了两次，请选择第一次或第二次打卡时刻。')
    if len(options) == 1 and occurrence is not None:
        raise AttendanceTimezoneError('当地这个钟点只出现一次，请清除原来的重复时刻选择后再提交。')
    selected = options[1] if occurrence == 'second' else options[0]
    offset_seconds = selected.utcoffset().total_seconds()
    if offset_seconds % 60:
        raise AttendanceTimezoneError('该历史时区的偏移无法按整分钟记录，请由考勤管理员核对。')
    return dict(occurred_at=selected.astimezone(timezone.utc).isoformat(),
                source_time_raw=selected.replace(tzinfo=None).isoformat(timespec='minutes'),
                group_timezone_history_id=history.id, source_utc_offset_minutes=int(offset_seconds // 60),
                local_timezone=history.timezone)


def record_fields(saved):
    if not saved:
        return {}
    return {**saved, 'occurred_at': datetime.fromisoformat(saved['occurred_at'])}
