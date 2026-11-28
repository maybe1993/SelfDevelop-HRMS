"""公出逐用途选卡和处理后异常；仅在服务器执行，不代替消费者接入。"""
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace as N

import pytest

from app.services.attendance_calc import PunchRow
from app.services.attendance_rules import Shift, ShiftSegment
from app.services.public_attendance_day import evaluate
from app.services.public_attendance_result import calculate
from app.services.public_attendance_source import ApprovedPublicSource
from app.services.rule_versions import digest


DAY = date(2026, 11, 2)
SHIFT = Shift('day', '白班', (ShiftSegment(540, 1080), ShiftSegment(720, 780, 'rest')))


def source(start=540, end=600, kind='outing', **kw):
    value = ApprovedPublicSource(1, 1, 'synthetic-source', 'a'*64, 1, kind, DAY, DAY, start, end)
    return replace(value, **kw)


def card(side, minute, ident=1, **kw):
    return PunchRow(DAY, side, minute, str(ident), 1, **kw, record_id=ident)


def run(cards=(), sources=(), **kw):
    args = dict(employee_id=1, day=DAY, shift=SHIFT, cards=cards, sources=sources,
                punch_required={'outing': False, 'business_trip': False})
    args.update(kw)
    return evaluate(**args)


def result(day, tolerances=(0, 0)):
    raw = N(standard_minutes=480, actual_minutes=0, late_minutes=0,
            early_leave_minutes=0, is_absent=True, is_missing_punch=True,
            exceptions='absent,missing_punch,legacy_warning', leave_minutes=0)
    return calculate(raw, dict(day=day, tolerances=tolerances, basis={'version': 'synthetic'}))


def test_one_out_card_and_first_hour_public_leave_seven_hours_unproved():
    d = run([card('punch_out', 1080)], [source()])
    value, basis = result(d)
    assert value['actual_minutes'] == 60 and value['unproved_minutes'] == 420
    assert value['is_missing_punch'] and not value['is_absent']
    assert value['exceptions'] == 'legacy_warning,missing_punch'
    assert basis['raw_result']['is_absent'] is True
    assert basis['digest'] == digest({k: v for k, v in basis.items() if k != 'digest'})


@pytest.mark.parametrize('kind', ['outing', 'business_trip'])
@pytest.mark.parametrize('start,end,public_start,public_end', [(600,1080,540,600), (540,1020,1020,1080)])
def test_approved_boundary_removes_only_covered_late_or_early(kind,start,end,public_start,public_end):
    d = run([card('punch_in', start), card('punch_out', end, 2)],
            [source(public_start, public_end, kind)])
    v, _ = result(d)
    assert v['actual_minutes'] == 480
    assert v['late_minutes'] == v['early_leave_minutes'] == v['unproved_minutes'] == 0
    assert not v['is_missing_punch'] and v['is_full_attendance']


def test_whole_day_approved_public_does_not_need_fictional_cards():
    v, _ = result(run(sources=[source(0,1440,'business_trip')]))
    assert v['actual_minutes'] == 480 and not v['is_missing_punch']
    assert not v['is_absent'] and v['exceptions'] == 'legacy_warning'


def test_same_day_outing_trip_union_and_nonexempt_leave():
    d = run(sources=[source(540,660), source(600,900,'business_trip',record_id=2)],
            exempt_leave=[(840,900)], deducted_leave=[(900,960)])
    c = d['coverage']
    assert c['actual_minutes'] == 300 and c['deducted_leave_minutes'] == 60
    assert c['outing_trip_overlap_minutes'] == 60 and c['unproved_minutes'] == 120
    assert c['actual_minutes'] + c['deducted_leave_minutes'] + c['unproved_minutes'] == 480


@pytest.mark.parametrize('cards', [[], [card('punch_in',540)], [card('punch_out',1080)]])
def test_required_public_missing_either_side_counts_no_unproven_minutes(cards):
    d = run(cards, [source()], punch_required={'outing':True})
    v, _ = result(d)
    assert v['actual_minutes'] == 0 and v['unproved_minutes'] == 480
    assert d['public_missing_punch'] and v['is_missing_punch'] and not v['is_absent']


def test_required_public_intersection_and_normal_punch_union():
    d = run([card('punch_in',570),card('punch_out',1080,2)], [source()],
            punch_required={'outing':True})
    assert d['coverage']['public_minutes'] == 30
    v, _ = result(d)
    assert v['actual_minutes'] == 450 and v['late_minutes'] == 30


def test_conflicting_cards_are_selected_separately_for_public_and_regular_work():
    cards = [card('punch_in',540,1,source_system='device',authenticated_device=True),
             card('punch_in',600,2,source_system='makeup_approval'), card('punch_out',1080,3)]
    d = run(cards,[source()],punch_required={'outing':True})
    assert d['public_sources'][0]['selected_card_ids'] == [3,1]
    assert d['normal_selected_card_ids'] == [3,2]
    assert d['public_sources'][0]['selection_basis'][0]['expected_minute'] == 540
    assert d['normal_selection_basis'][0]['expected_minute'] == 600
    assert d['coverage']['actual_minutes'] == 480


def test_same_distance_different_clock_values_requires_review():
    cards = [card('punch_in',530,1,source_system='device',authenticated_device=True),
             card('punch_in',550,2,source_system='makeup_approval'), card('punch_out',1080,3)]
    with pytest.raises(ValueError,match='一样近'):
        run(cards,[source()],punch_required={'outing':True})


def test_explicit_crossday_axis_keeps_break_and_does_not_mix_next_day_cards():
    night = Shift('night','夜班',(ShiftSegment(1320,1800),ShiftSegment(1500,1530,'rest')))
    d = run([card('punch_in',1380),card('punch_out',1800,2)], [source(1320,1440)],shift=night)
    v, _ = result(d)
    assert v['standard_minutes'] == v['actual_minutes'] == 450 and not v['is_missing_punch']
    with pytest.raises(ValueError,match='归属'):
        run([replace(card('punch_out',360),work_date=DAY+timedelta(days=1))],shift=night)
    with pytest.raises(ValueError,match='跨天'):
        run([card('punch_in',1320),card('punch_out',360,2)],shift=night)


def test_rest_day_gets_no_attendance_or_automatic_overtime():
    v, _ = result(run(sources=[source(0,1440)],shift=Shift('rest','休息',(),day_type='rest')))
    assert v['standard_minutes'] == v['actual_minutes'] == v['unproved_minutes'] == 0
    assert not v['is_full_attendance'] and not v['is_missing_punch']
    assert 'overtime_minutes' not in v


def test_punch_exempt_still_applies_nonexempt_leave_and_public_punch_requirement():
    d = run(sources=[source()],punch_exempt=True,exempt_leave=[(840,900)],deducted_leave=[(900,960)])
    v, _ = result(d)
    assert v['actual_minutes'] == 420 and not v['is_missing_punch']
    required = run(sources=[source()],punch_exempt=True,punch_required={'outing':True})
    assert result(required)[0]['is_missing_punch']


def test_actual_public_minutes_are_not_subject_to_statistics_rounding():
    d = run(sources=[source(540,577)])
    assert d['coverage']['actual_minutes'] == 37
    assert result(d)[0]['unproved_minutes'] == 443


def test_tolerances_remove_only_uncovered_work_minutes_not_approved_public_or_break():
    d = run([card('punch_in',790),card('punch_out',1070,2)], [source(540,720)])
    v, _ = result(d,(5,5))
    assert v['late_minutes'] == v['early_leave_minutes'] == 5


def test_duplicate_same_source_is_idempotent_but_different_content_is_rejected():
    s = source()
    assert run(sources=[s,s]) == run(sources=[s])
    with pytest.raises(ValueError,match='不同内容'):
        run(sources=[s,replace(s,end_minute=630)])


@pytest.mark.parametrize('patch', [dict(employee_id=2),dict(kind='other')])
def test_other_employee_and_unknown_kind_cannot_supply_coverage(patch):
    with pytest.raises(ValueError):run(sources=[source(**patch)])


@pytest.mark.parametrize('policy',[{}, {'outing':1}, {'other':False}])
def test_missing_or_invalid_punch_requirement_does_not_default_to_exempt(policy):
    with pytest.raises(ValueError):run(sources=[source()],punch_required=policy)


@pytest.mark.parametrize('cards',[[card('punch_in',True)], [replace(card('punch_in',540),employee_id=2)]])
def test_malformed_card_never_becomes_valid_attendance(cards):
    with pytest.raises(ValueError):run(cards)


def test_overlapping_exempt_and_deducted_leave_requires_review():
    with pytest.raises(ValueError):run(exempt_leave=[(540,600)],deducted_leave=[(570,630)])


@pytest.mark.parametrize('tolerance',[(True,0),(-1,0),(0,'5')])
def test_invalid_tolerance_is_rejected_instead_of_altering_exceptions(tolerance):
    with pytest.raises(ValueError):result(run(),tolerance)


def test_stopped_or_invalid_entry_preserves_caller_result_instead_of_falling_back():
    with pytest.raises(ValueError,match='已暂停'):
        calculate(None,{'error':'公出方案已暂停，请先核对'})
    assert calculate(None,None) == (None,None)
