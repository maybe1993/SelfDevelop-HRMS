"""请假扣除的纯计算合成资料；可信批准来源另用真实 HTTP 检查。"""
from datetime import date, datetime, time, timedelta

import pytest

from app.core.attendance_timezones import local_to_utc
from app.services.attendance_calc import PunchRow, summarize_day
from app.services.attendance_rules import PunchRule
from app.services.daily_time_intervals import context_for_day, subtract
from app.services.daily_timezone_leaves import VerifiedLeaveDay
from app.services.leave_work_minutes import union_intervals, work_intervals
from app.services.overtime_intervals import subtract as wall_subtract
from tests.test_daily_time_intervals import card, history, shift


def coverage(day, schedule, spans):
    spans = union_intervals(spans)
    anchor = datetime.combine(day, time())
    actual = tuple((local_to_utc(anchor + timedelta(minutes=a), 'America/New_York'),
                    local_to_utc(anchor + timedelta(minutes=b), 'America/New_York')) for a, b in spans)
    remaining = wall_subtract(work_intervals(schedule), spans)
    return VerifiedLeaveDay(tuple(spans), actual, sum(b - a for a, b in spans),
        (remaining[0][0], remaining[-1][1]) if remaining else None, {'policy':'synthetic-calculation-only'})


def calculate(day, cards, spans):
    schedule = shift()
    leave = coverage(day, schedule, spans)
    return summarize_day(work_date=day, rows=[PunchRow(day, row.punch_type, row.punch_minute,
        record_id=row.id) for row in cards], shift=schedule, rule=PunchRule(),
        time_context=context_for_day(history(day), cards, day), time_leave=leave,
        leave_minutes=leave.wall_minutes, leave_intervals=spans)


@pytest.mark.parametrize('day,start,end', [
    (date(2026, 3, 7), '2026-03-08T03:00:00+00:00', '2026-03-08T10:00:00+00:00'),
    (date(2026, 10, 31), '2026-11-01T02:00:00+00:00', '2026-11-01T11:00:00+00:00'),
])
def test_leave_covers_clock_change_and_is_removed_in_actual_time_once(day, start, end):
    result = calculate(day, [card(day, 'punch_in', 1320, start, 41),
        card(day, 'punch_out', 1800, end, 42)], [(1380, 1680)])
    assert result.standard_minutes == 480 and result.leave_minutes == 300
    assert result.actual_minutes == 180 and result.total_ot_minutes == 0
    assert not result.missing_punch and not result.absent


def test_overlapping_leave_does_not_double_subtract_and_total_seconds_floor_once():
    day = date(2026, 7, 15)
    result = calculate(day, [card(day, 'punch_in', 1320, '2026-07-16T02:00:20+00:00', 41),
        card(day, 'punch_out', 1799, '2026-07-16T09:59:40+00:00', 42)], [(1380, 1560), (1500, 1740)])
    assert result.leave_minutes == 360
    # 两段各59分40秒，总119分20秒，应计119，不逐段截成118。
    assert result.actual_minutes == 119
    assert len(result.normal_time_basis['accepted_utc_intervals']) == 2


@pytest.mark.parametrize('cards,spans,actual,missing', [
    ([], [(1320, 1800)], 0, False),
    ([], [(1320, 1440)], 0, True),
])
def test_full_leave_needs_no_punch_but_partial_leave_does_not_invent_missing_attendance(cards, spans, actual, missing):
    result = calculate(date(2026, 7, 15), cards, spans)
    assert result.actual_minutes == actual and result.missing_punch is missing
    assert not result.absent and result.total_ot_minutes == 0


def test_utc_subtract_retains_only_uncovered_parts_and_unions_repeated_masks():
    a = local_to_utc(datetime(2026, 7, 15), 'America/New_York')
    h = timedelta(hours=1)
    assert subtract([(a, a + 4*h)], [(a+h, a+3*h), (a+2*h, a+3*h)]) == [(a, a+h), (a+3*h, a+4*h)]
