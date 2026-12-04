"""时区基础专项：只在服务器执行，不代表历史分组或考勤工资整合验收。"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from app.core import attendance_timezones as zones


@pytest.mark.parametrize('key,minutes', [
    ('UTC+8', 480), ('UTC+9', 540), ('UTC+7', 420), ('UTC+0', 0),
    ('UTC-5', -300), ('UTC-8', -480), ('UTC', 0), ('UTC-0', 0),
    ('UTC+05:30', 330), ('UTC+05:45', 345), ('UTC-03:30', -210),
])
def test_legacy_and_fractional_offsets_preserve_original_value(key, minutes):
    spec = zones.parse_timezone(key)
    assert spec.key == key
    assert spec.kind == 'fixed_offset'
    assert spec.tzinfo.utcoffset(None) == timedelta(minutes=minutes)
    assert zones.local_to_utc(datetime(2026, 12, 1, 9), spec) == (
        datetime(2026, 12, 1, 9, tzinfo=timezone.utc) - timedelta(minutes=minutes))


@pytest.mark.parametrize('value', [
    None, 8, '', ' UTC+8', 'UTC+8 ', 'utc+8', 'UTC+24', 'UTC-24:00',
    'UTC+05:60', 'UTC+5.5', 'UTC+8:0', 'UTC+008', '../Asia/Shanghai',
    '/Asia/Shanghai', 'Asia//Shanghai', 'Not/A_Real_Zone', 'localtime',
    'posixrules', 'posix/Asia/Shanghai', 'right/Asia/Shanghai',
])
def test_bad_timezone_does_not_fall_back_to_host_or_beijing(value):
    with pytest.raises(zones.AttendanceTimezoneError):
        zones.parse_timezone(value)


def test_region_uses_date_specific_offsets_and_keeps_key():
    spec = zones.parse_timezone('America/New_York')
    assert spec.key == 'America/New_York'
    assert spec.kind == 'region'
    assert zones.local_to_utc(datetime(2026, 1, 15, 9), spec) == datetime(2026, 1, 15, 14, tzinfo=timezone.utc)
    assert zones.local_to_utc(datetime(2026, 7, 15, 9), spec) == datetime(2026, 7, 15, 13, tzinfo=timezone.utc)
    # 固定偏移的旧值不会被猜成采用夏令时的美国地区。
    assert zones.local_to_utc(datetime(2026, 7, 15, 9), 'UTC-5') == datetime(2026, 7, 15, 14, tzinfo=timezone.utc)


@pytest.mark.parametrize('start,end,actual_hours', [
    (datetime(2026, 3, 7, 22), datetime(2026, 3, 8, 6), 7),
    (datetime(2026, 10, 31, 22), datetime(2026, 11, 1, 6), 9),
])
def test_dst_overnight_agreed_eight_hours_but_actual_seven_or_nine(start, end, actual_hours):
    assert zones.wall_duration(start, end) == timedelta(hours=8)
    actual_start = zones.local_to_utc(start, 'America/New_York')
    actual_end = zones.local_to_utc(end, 'America/New_York')
    assert zones.elapsed_duration(actual_start, actual_end) == timedelta(hours=actual_hours)
    # 同一 ZoneInfo 的 datetime 不能直接相减当作真实经过时长。
    spec = zones.parse_timezone('America/New_York')
    assert zones.elapsed_duration(start.replace(tzinfo=spec.tzinfo), end.replace(tzinfo=spec.tzinfo)) == timedelta(hours=actual_hours)


@pytest.mark.parametrize('fold', [0, 1])
def test_autumn_repeated_local_time_without_source_offset_is_not_guessed(fold):
    local = datetime(2026, 11, 1, 1, 30, fold=fold)
    with pytest.raises(zones.AttendanceTimezoneError, match='两次'):
        zones.local_to_utc(local, 'America/New_York')
    with pytest.raises(zones.AttendanceTimezoneError, match='两次'):
        zones.aware_to_utc(local.replace(tzinfo=ZoneInfo('America/New_York')))


def test_explicit_offsets_distinguish_two_autumn_punches():
    first = datetime.fromisoformat('2026-11-01T01:30:00-04:00')
    second = datetime.fromisoformat('2026-11-01T01:30:00-05:00')
    assert zones.aware_to_utc(first) == datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)
    assert zones.aware_to_utc(second) == datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)
    assert zones.elapsed_duration(first, second) == timedelta(hours=1)


@pytest.mark.parametrize('fold', [0, 1])
def test_spring_missing_local_time_is_not_shifted_into_a_real_time(fold):
    local = datetime(2026, 3, 8, 2, 30, fold=fold)
    with pytest.raises(zones.AttendanceTimezoneError, match='跳过'):
        zones.local_to_utc(local, 'America/New_York')
    with pytest.raises(zones.AttendanceTimezoneError, match='跳过'):
        zones.aware_to_utc(local.replace(tzinfo=ZoneInfo('America/New_York')))


def test_three_explicit_source_modes_can_refer_to_same_actual_punch():
    # 来源配置分别声明员工当地时间、北京时间、带偏移时间；本函数不猜来源。
    employee_local = zones.local_to_utc(datetime(2026, 7, 15, 9), 'America/New_York')
    beijing = zones.local_to_utc(datetime(2026, 7, 15, 21), 'Asia/Shanghai')
    explicit_offset = zones.aware_to_utc(datetime.fromisoformat('2026-07-15T09:00:00-04:00'))
    assert employee_local == beijing == explicit_offset == datetime(2026, 7, 15, 13, tzinfo=timezone.utc)


@pytest.mark.parametrize('value', [None, '2026-12-01T09:00:00', datetime(2026, 12, 1, 9)])
def test_actual_time_requires_offset_or_strict_local_resolution(value):
    with pytest.raises(zones.AttendanceTimezoneError):
        zones.aware_to_utc(value)


def test_wall_and_actual_inputs_are_not_silently_mixed_or_reversed():
    local = datetime(2026, 12, 1, 9)
    aware = local.replace(tzinfo=timezone.utc)
    with pytest.raises(zones.AttendanceTimezoneError):
        zones.local_to_utc(aware, 'Asia/Shanghai')
    with pytest.raises(zones.AttendanceTimezoneError):
        zones.wall_duration(local, aware)
    with pytest.raises(zones.AttendanceTimezoneError, match='结束'):
        zones.wall_duration(local, local - timedelta(seconds=1))
    with pytest.raises(zones.AttendanceTimezoneError, match='结束'):
        zones.elapsed_duration(aware, aware - timedelta(seconds=1))
    assert zones.wall_duration(local, local) == timedelta(0)
    assert zones.elapsed_duration(aware, aware) == timedelta(0)


def test_enumeration_returns_installed_regions_and_not_reversed_sign_etc_options():
    keys = zones.available_timezone_keys()
    assert keys == sorted(set(keys))
    assert {'UTC', 'Asia/Shanghai', 'America/New_York'} <= set(keys)
    assert not any(key.startswith('Etc/') for key in keys)
    assert not any(key.startswith(('posix/', 'right/')) for key in keys)


def test_no_region_database_does_not_offer_only_utc_as_success(monkeypatch):
    monkeypatch.setattr(zones, 'available_timezones', lambda: {'UTC'})
    with pytest.raises(zones.AttendanceTimezoneError, match='缺少'):
        zones.available_timezone_keys()


def test_missing_region_data_does_not_change_legacy_fixed_offset(monkeypatch):
    def missing(key):
        raise ZoneInfoNotFoundError(key)
    monkeypatch.setattr(zones, 'ZoneInfo', missing)
    with pytest.raises(zones.AttendanceTimezoneError, match='无法读取'):
        zones.parse_timezone('America/New_York')
    assert zones.parse_timezone('UTC+8').tzinfo.utcoffset(None) == timedelta(hours=8)
