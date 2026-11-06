from datetime import date

import pytest

from app.services.attendance_calc import PunchRow
from app.services.attendance_rules import Shift, ShiftSegment
from app.services.day_policy_context import calculate as crossday_overtime
from app.services.leave_work_minutes import LeaveInterval
from app.services.overtime_intervals import calculate as same_day_overtime
from app.services.punch_selection import regular_boundaries, select_cards

DAY = date(2026, 11, 2)


def card(side, minute, device=False):
    return PunchRow(DAY, side, minute, source_system='device' if device else 'makeup_approval',
                    authenticated_device=device)


def test_regular_leave_and_approved_overtime_use_different_cards():
    shift = Shift(code='day', name='日班', segments=[ShiftSegment(540, 1080, 'work')])
    rows = [card('punch_in', 540), card('punch_in', 600, True),
            card('punch_out', 1080), card('punch_out', 1200, True)]
    leave = LeaveInterval(DAY, DAY, 540, 600)
    _, normal = select_cards(rows, regular_boundaries(DAY, shift, [leave]))
    assert [(c['expected_minute'], c['selected_minute']) for c in normal] == [(600, 600), (1080, 1080)]
    evidence = []
    minutes, intervals, _ = same_day_overtime([(1080, 1200)], rows, shift, 'work', evidence)
    assert minutes == 120 and intervals == [[1080, 1200]]
    assert evidence[0]['cards'][1]['selected_minute'] == 1200


def test_equal_distance_distinct_times_require_review():
    rows = [card('punch_out', 1075), card('punch_out', 1085, True)]
    with pytest.raises(ValueError, match='一样近'):
        select_cards(rows, (540, 1080))
    _, evidence = select_cards([card('punch_out', 1080), card('punch_out', 1080, True)], (540, 1080))
    assert evidence[0]['selected_minute'] == 1080


def test_crossday_overtime_selects_next_day_boundary():
    night = Shift(code='night', name='夜班', segments=[ShiftSegment(1320, 1800, 'work')])
    rest = Shift(code='rest', name='休息', segments=[])
    rows = [card('punch_in', 1320), card('punch_out', 1800), card('punch_out', 1860, True)]
    context = {'errors': [], 'shifts': {-1: rest, 0: night, 1: rest},
               'punches': {-1: [], 0: rows, 1: []},
               'records': [{'status': 'approved', 'start_minute': 1380,
                            'end_date': '2026-11-03', 'end_minute': 420}]}
    evidence = []
    minutes, intervals, _ = crossday_overtime(context, DAY, 'work', evidence)
    assert minutes == 60 and intervals == [[1800, 1860]]
    assert evidence[0]['cards'][0]['selected_minute'] == 1860
