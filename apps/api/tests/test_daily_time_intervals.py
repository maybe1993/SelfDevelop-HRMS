"""普通日报真实经过时长合成专项；不代替服务器入口、权限或工资验收。"""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.attendance_timezones import AttendanceTimezoneError
from app.services.attendance_calc import PunchRow, summarize_day
from app.services.attendance_rules import PunchRule, Shift, ShiftSegment
from app.services.daily_time_intervals import (
    context_for_day, history_token, intersect, merge, punch_time_token, scheduled_utc_intervals,
)


def shift(segments=None, **patch):
    return Shift('synthetic', '合成班次', segments or (ShiftSegment(1320, 1800),), **patch)


def history(day, zone='America/New_York', **patch):
    return SimpleNamespace(id=17, employee_id=31, group_id=13, timezone=zone,
                           effective_date=day, **patch)


def card(day, side, wall, actual, key, **patch):
    body = dict(id=key, employee_id=31, work_date=day, punch_type=side, punch_minute=wall,
        occurred_at=datetime.fromisoformat(actual), group_timezone_history_id=17,
        local_timezone='America/New_York', source_time_policy_id=23,
        source_time_raw=actual, source_utc_offset_minutes=0)
    return SimpleNamespace(**(body | patch))


def calculate(day, schedule, cards, **patch):
    ctx = context_for_day(history(day), cards, day)
    rows = [PunchRow(day, row.punch_type, row.punch_minute, record_id=row.id) for row in cards]
    return summarize_day(work_date=day, rows=rows, shift=schedule, rule=PunchRule(),
                         time_context=ctx, **patch)


@pytest.mark.parametrize('day,start,end,minutes', [
    (date(2026, 3, 7), '2026-03-08T03:00:00+00:00', '2026-03-08T10:00:00+00:00', 420),
    (date(2026, 10, 31), '2026-11-01T02:00:00+00:00', '2026-11-01T11:00:00+00:00', 540),
])
def test_normal_daily_entry_uses_actual_seven_or_nine_hours_without_automatic_overtime(day, start, end, minutes):
    cards = [card(day, 'punch_in', 1320, start, 41), card(day, 'punch_out', 1800, end, 42)]
    before = deepcopy([vars(row) for row in cards])
    result = calculate(day, shift(), cards)
    assert result.standard_minutes == 480 and result.actual_minutes == minutes
    assert result.total_ot_minutes == 0
    assert not result.missing_punch and not result.absent
    assert result.late_minutes == result.early_minutes == 0
    assert result.normal_time_basis['actual_minutes'] == minutes
    assert result.normal_time_basis['group_timezone_history_id'] == 17
    assert [vars(row) for row in cards] == before


def test_day_shift_clips_extra_time_and_deducts_one_fixed_lunch_once():
    day = date(2026, 7, 15)
    cards = [card(day, 'punch_in', 480, '2026-07-15T12:00:00+00:00', 41),
             card(day, 'punch_out', 1140, '2026-07-15T23:00:00+00:00', 42)]
    # 使用规范化后的净班段；原班次标准数只由班次定义，不在这里修正。
    schedule = shift((ShiftSegment(540, 720), ShiftSegment(720, 780, 'rest'), ShiftSegment(780, 1080)))
    result = calculate(day, schedule, cards)
    assert result.actual_minutes == result.standard_minutes == 480
    assert result.total_ot_minutes == 0
    assert len(result.normal_time_basis['accepted_utc_intervals']) == 2


@pytest.mark.parametrize('day,start,end,actual', [
    (date(2026, 3, 7), '2026-03-08T03:00:00+00:00', '2026-03-08T10:00:00+00:00', 360),
    (date(2026, 10, 31), '2026-11-01T02:00:00+00:00', '2026-11-01T11:00:00+00:00', 480),
])
def test_night_fixed_rest_at_three_to_four_is_subtracted_once(day, start, end, actual):
    schedule = shift((ShiftSegment(1320, 1620), ShiftSegment(1620, 1680, 'rest'), ShiftSegment(1680, 1800)))
    cards = [card(day, 'punch_in', 1320, start, 41), card(day, 'punch_out', 1800, end, 42)]
    result = calculate(day, schedule, cards)
    assert result.standard_minutes == 420 and result.actual_minutes == actual
    assert result.total_ot_minutes == 0


@pytest.mark.parametrize('sides', [(), ('punch_in',), ('punch_out',)])
def test_no_or_single_card_does_not_invent_attendance_or_mark_absent(sides):
    day = date(2026, 7, 15)
    all_cards = [card(day, 'punch_in', 1320, '2026-07-16T02:00:00+00:00', 41),
                 card(day, 'punch_out', 1800, '2026-07-16T10:00:00+00:00', 42)]
    result = calculate(day, shift(), [row for row in all_cards if row.punch_type in sides])
    assert result.actual_minutes == result.total_ot_minutes == 0
    assert result.missing_punch and not result.absent
    assert result.exception_flags == ['missing_punch']


def test_rest_shift_does_not_generate_attendance_or_overtime_even_with_cards():
    day = date(2026, 7, 15)
    rest = Shift('rest', '休息班', (), day_type='rest')
    cards = [card(day, 'punch_in', 540, '2026-07-15T13:00:00+00:00', 41),
             card(day, 'punch_out', 1080, '2026-07-15T22:00:00+00:00', 42)]
    result = calculate(day, rest, cards)
    assert result.actual_minutes == result.standard_minutes == result.total_ot_minutes == 0
    assert not result.missing_punch and not result.absent


@pytest.mark.parametrize('segment', [ShiftSegment(90, 240), ShiftSegment(120, 240)])
def test_ambiguous_or_missing_shift_boundary_does_not_fall_back_to_wall_minutes(segment):
    day = date(2026, 11, 1) if segment.start_minute == 90 else date(2026, 3, 8)
    with pytest.raises(AttendanceTimezoneError):
        calculate(day, shift((segment,)), [])


@pytest.mark.parametrize('patch', [dict(leave_minutes=30), dict(leave_intervals=[(540, 570)]),
                                 dict(time_blockers=['public']), dict(time_blockers=['overtime'])])
def test_complex_coverage_is_explicitly_blocked(patch):
    day = date(2026, 7, 15)
    with pytest.raises(AttendanceTimezoneError, match='尚待核对'):
        calculate(day, shift(), [], **patch)


@pytest.mark.parametrize('patch', [dict(irregular=True), dict(flexible_minutes=30), dict(punch_required=False)])
def test_unsupported_shift_modes_do_not_silently_use_old_engine(patch):
    with pytest.raises(AttendanceTimezoneError):
        calculate(date(2026, 7, 15), shift(**patch), [])


@pytest.mark.parametrize('bad', ['legacy', 'history', 'zone', 'policy', 'instant', 'wall', 'employee'])
def test_incomplete_or_mismatched_punch_basis_is_not_guessed(bad):
    day = date(2026, 7, 15)
    row = card(day, 'punch_in', 540, '2026-07-15T13:00:00+00:00', 41)
    if bad == 'legacy':
        row = SimpleNamespace(id=41, punch_minute=540)
    elif bad == 'history': row.group_timezone_history_id = 18
    elif bad == 'zone': row.local_timezone = 'UTC-4'
    elif bad == 'policy': row.source_time_policy_id = None
    elif bad == 'instant': row.occurred_at = datetime(2026, 7, 15, 13)
    elif bad == 'wall': row.punch_minute = 600
    elif bad == 'employee': row.employee_id = 32
    with pytest.raises(AttendanceTimezoneError):
        context_for_day(history(day), [row], day)


def test_unregistered_legacy_punches_keep_old_path_but_new_punch_requires_history():
    day = date(2026, 7, 15)
    assert context_for_day(None, [SimpleNamespace(id=1)], day) is None
    assert punch_time_token(SimpleNamespace(id=1)) is None
    old = summarize_day(work_date=day, rows=[PunchRow(day, 'punch_in', 1320),
        PunchRow(day, 'punch_out', 1800)], shift=shift(), rule=PunchRule())
    assert old.actual_minutes == old.standard_minutes == 480
    assert old.normal_time_basis is None
    row = card(day, 'punch_in', 540, '2026-07-15T13:00:00+00:00', 41)
    with pytest.raises(AttendanceTimezoneError, match='缺少'):
        context_for_day(None, [row], day)


def test_day_total_counts_only_complete_minutes_after_combining_work_periods():
    day = date(2026, 7, 15)
    schedule = shift((ShiftSegment(540, 720), ShiftSegment(720, 780, 'rest'), ShiftSegment(780, 1080)))
    cards = [card(day, 'punch_in', 540, '2026-07-15T13:00:10+00:00', 41),
             card(day, 'punch_out', 1079, '2026-07-15T21:59:50+00:00', 42)]
    result = calculate(day, schedule, cards)
    assert result.actual_minutes == 479
    assert result.standard_minutes == 480
    assert result.normal_time_basis['accepted_utc_intervals'] == [
        ['2026-07-15T13:00:10+00:00', '2026-07-15T16:00:00+00:00'],
        ['2026-07-15T17:00:00+00:00', '2026-07-15T21:59:50+00:00'],
    ]


def test_new_time_and_history_signature_tokens_detect_changes_but_legacy_has_no_token():
    day = date(2026, 7, 15)
    row = card(day, 'punch_in', 540, '2026-07-15T13:00:00+00:00', 41)
    original = punch_time_token(row)
    row.occurred_at += timedelta(minutes=1)
    assert punch_time_token(row) != original
    row.occurred_at -= timedelta(minutes=1)
    row.source_time_policy_id += 1
    assert punch_time_token(row) != original
    old = history_token(history(day))
    assert history_token(history(day, zone='UTC-4')) != old
    assert history_token(history(day + timedelta(days=1))) != old


def test_interval_intersection_unions_duplicates_and_rejects_reverse_order():
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    hour = timedelta(hours=1)
    spans = [(anchor, anchor + 2 * hour), (anchor + hour, anchor + 3 * hour)]
    assert intersect(spans, [(anchor + hour, anchor + 4 * hour)]) == [(anchor + hour, anchor + 3 * hour)]
    assert merge([]) == []
    with pytest.raises(AttendanceTimezoneError):
        merge([(anchor + hour, anchor)])
    with pytest.raises(AttendanceTimezoneError):
        intersect([(anchor.replace(tzinfo=None), (anchor + hour).replace(tzinfo=None))],
                  [(anchor, anchor + hour)])


@pytest.mark.parametrize('different', [False, True])
def test_duplicate_same_instant_does_not_double_count_but_unresolved_multiple_instants_pause(different):
    day = date(2026, 7, 15)
    cards = [card(day, 'punch_in', 1320, '2026-07-16T02:00:00+00:00', 41),
             card(day, 'punch_in', 1321 if different else 1320,
                  '2026-07-16T02:01:00+00:00' if different else '2026-07-16T02:00:00+00:00', 43),
             card(day, 'punch_out', 1800, '2026-07-16T10:00:00+00:00', 42)]
    if different:
        with pytest.raises(AttendanceTimezoneError, match='多张'):
            calculate(day, shift(), cards)
    else:
        assert calculate(day, shift(), cards).actual_minutes == 480
