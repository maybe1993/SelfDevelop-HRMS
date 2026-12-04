"""考勤时区换算基础；不替调用方决定员工归属或历史设置。"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
import re
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones


class AttendanceTimezoneError(ValueError):
    """时区或时间依据不足，不能安全换算。"""


@dataclass(frozen=True)
class TimezoneSpec:
    key: str
    kind: Literal['region', 'fixed_offset']
    tzinfo: tzinfo


_OFFSET = re.compile(r'UTC([+-])([0-9]{1,2})(?::([0-9]{2}))?\Z')
_REGIONS = frozenset(('Africa', 'America', 'Antarctica', 'Arctic', 'Asia',
                      'Atlantic', 'Australia', 'Europe', 'Indian', 'Pacific'))


def parse_timezone(value: str) -> TimezoneSpec:
    """保留原值；固定偏移只表示偏移，不推断任何地区或夏令时。"""
    if (not isinstance(value, str) or not value or value != value.strip()
            or value in ('localtime', 'posixrules') or value.startswith(('posix/', 'right/'))):
        raise AttendanceTimezoneError('请由考勤管理员选择可核对的时区。')
    if value == 'UTC':
        return TimezoneSpec(value, 'fixed_offset', timezone.utc)
    match = _OFFSET.fullmatch(value)
    if match:
        sign, hours, minutes = match.groups()
        hours, minutes = int(hours), int(minutes or 0)
        if hours > 23 or minutes > 59:
            raise AttendanceTimezoneError('固定时差格式有误，请由考勤管理员核对。')
        delta = timedelta(hours=hours, minutes=minutes)
        return TimezoneSpec(value, 'fixed_offset', timezone(-delta if sign == '-' else delta))
    try:
        zone = ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise AttendanceTimezoneError('这个时区无法读取，请由考勤管理员核对名称和服务器时区资料。') from None
    return TimezoneSpec(value, 'region', zone)


def available_timezone_keys() -> list[str]:
    """提供服务器实际可读的地区键（包括库保留的地区别名）及 UTC。"""
    keys = sorted({'UTC'} | {key for key in available_timezones()
                            if key.partition('/')[0] in _REGIONS})
    if not any(key != 'UTC' for key in keys):
        raise AttendanceTimezoneError('服务器缺少地区时区资料，请先补齐后再设置。')
    return keys


def _naive(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is not None:
        raise AttendanceTimezoneError('请提供未附带时差的当地日期和时间，并明确选择时区。')


def local_utc_candidates(value: datetime, zone: str | TimezoneSpec) -> tuple[datetime, ...]:
    """在地区实际的钟表规则中按时间顺序列出有效时刻。"""
    _naive(value)
    spec = parse_timezone(zone) if isinstance(zone, str) else zone
    if not isinstance(spec, TimezoneSpec):
        raise AttendanceTimezoneError('请由考勤管理员选择可核对的时区。')
    candidates = set()
    for fold in (0, 1):
        instant = value.replace(tzinfo=spec.tzinfo, fold=fold).astimezone(timezone.utc)
        if instant.astimezone(spec.tzinfo).replace(tzinfo=None) == value:
            candidates.add(instant)
    return tuple(sorted(candidates))


def local_to_utc(value: datetime, zone: str | TimezoneSpec) -> datetime:
    """当地钟表时间只能对应唯一时刻；不接受 fold 作为来源中的明确时差。"""
    candidates = local_utc_candidates(value, zone)
    if not candidates:
        raise AttendanceTimezoneError('当地调整时钟时跳过了这个时刻，请核对原始打卡时间。')
    if len(candidates) != 1:
        raise AttendanceTimezoneError('当地调整时钟时出现了两次这个时刻，请提供带明确时差的原始时间。')
    return candidates[0]


def aware_to_utc(value: datetime) -> datetime:
    """带明确偏移的时间可直接换算；手工附上的地区时区仍须核对重复和跳时。"""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise AttendanceTimezoneError('原始时间缺少明确时差，请先核对打卡来源的时间设置。')
    if isinstance(value.tzinfo, ZoneInfo):
        return local_to_utc(value.replace(tzinfo=None), parse_timezone(value.tzinfo.key))
    if not isinstance(value.tzinfo, timezone):
        raise AttendanceTimezoneError('原始时间的时差依据无法核对，请提供带明确时差的时间。')
    return value.astimezone(timezone.utc)


def wall_duration(start: datetime, end: datetime) -> timedelta:
    """约定排班时长：按所填日期和钟表时刻相减，跨午夜必须填写次日。"""
    _naive(start)
    _naive(end)
    result = end - start
    if result < timedelta(0):
        raise AttendanceTimezoneError('结束时间早于开始时间，请核对日期；跨午夜需填写次日。')
    return result


def elapsed_duration(start: datetime, end: datetime) -> timedelta:
    """实际经过时长：先核对时刻并统一到 UTC，再计算，不按钟表差推断。"""
    result = aware_to_utc(end) - aware_to_utc(start)
    if result < timedelta(0):
        raise AttendanceTimezoneError('实际结束时刻早于开始时刻，请核对原始时间。')
    return result
