"""已确认的缺卡结账例子；纯时段基础，不代表入口或工资已接入。"""
from copy import deepcopy
import json
import pytest

from app.services.public_attendance_intervals import coverage
from app.services.attendance_closing_result import calculate

WORK = [(540, 720), (780, 1080)]


def result(*, confirmed=False, missing=True, work=WORK, exempt=False, **kwargs):
    c = coverage(work=work, punch_exempt=exempt, **kwargs)
    return calculate(c, missing_punch=missing, confirmed=confirmed, punch_exempt=exempt)


@pytest.mark.parametrize('confirmed', [False, True])
def test_one_out_card_with_one_hour_outing_only_counts_proven_hour(confirmed):
    # 单侧卡不能提供完整在岗区间，不传成一整天的打卡覆盖。
    r = result(confirmed=confirmed, outings=[(540, 600)])
    assert r['actual_minutes'] == 60 and r['unproved_minutes'] == 420
    assert r['absent_minutes'] == (420 if confirmed else 0)
    assert r['pending_makeup_minutes'] == (0 if confirmed else 420)
    assert r['is_absent'] is confirmed


@pytest.mark.parametrize('confirmed', [False, True])
def test_two_sides_missing_do_not_automatically_close(confirmed):
    r = result(confirmed=confirmed)
    assert r['scheduled_minutes'] == 480 and r['actual_minutes'] == 0
    assert r['absent_minutes'] == (480 if confirmed else 0)
    assert r['phase'] == ('closed' if confirmed else 'pending')


def test_approved_leave_removed_before_absence_and_not_deducted_twice():
    r = result(confirmed=True, deducted_leave=[(540, 600)], outings=[(540, 660)])
    assert r['deducted_leave_minutes'] == 60
    assert r['actual_minutes'] == 60 and r['absent_minutes'] == 360
    assert r['actual_minutes'] + r['deducted_leave_minutes'] + r['absent_minutes'] == 480


def test_leave_exemption_counts_attendance_but_other_leave_stays_deducted():
    r = result(confirmed=True, exempt_leave=[(540, 600)],
               deducted_leave=[(600, 660)], outings=[(540, 660)])
    assert r['actual_minutes'] == 60 and r['deducted_leave_minutes'] == 60
    assert r['absent_minutes'] == 360


def test_full_punch_exemption_does_not_create_absence_or_overtime():
    r = result(confirmed=True, exempt=True, deducted_leave=[(540, 600)])
    assert r['actual_minutes'] == 420 and r['absent_minutes'] == 0
    assert r['deducted_leave_minutes'] == 60
    assert 'overtime_minutes' not in r


def test_full_public_coverage_even_without_cards_has_no_absence():
    r = result(confirmed=True, missing=False, outings=[(540, 600)], trips=[(570, 1080)])
    assert r['actual_minutes'] == 480 and not r['is_absent']
    assert r['coverage']['outing_trip_overlap_minutes'] == 30


def test_required_public_card_missing_does_not_erase_other_proven_work():
    # 需打卡的外出没有完整卡，所以不能提供公出覆盖；另一份有效出差照常保留。
    r = result(confirmed=True, trips=[(540, 600)])
    assert r['actual_minutes'] == 60 and r['absent_minutes'] == 420


def test_complete_cards_late_or_early_not_charged_as_absence_again():
    r = result(confirmed=True, missing=False, punch=[(600, 1020)])
    assert r['actual_minutes'] == 360 and r['unproved_minutes'] == 120
    assert r['absent_minutes'] == r['pending_makeup_minutes'] == 0


def test_rest_day_does_not_gain_work_or_absence_from_public():
    r = result(confirmed=True, work=[], outings=[(540, 1080)])
    assert r['actual_minutes'] == r['absent_minutes'] == r['scheduled_minutes'] == 0


def test_crossnight_uses_explicit_relative_axis_and_deducts_break():
    r = result(confirmed=True, work=[(1320, 1560), (1620, 1800)],
               trips=[(1320, 1440)], deducted_leave=[(1440, 1500)])
    assert r['scheduled_minutes'] == 420 and r['actual_minutes'] == 120
    assert r['deducted_leave_minutes'] == 60 and r['absent_minutes'] == 240


def test_exact_minutes_not_rounded_or_capped_by_statistical_rules():
    r = result(confirmed=True, outings=[(540, 577)])
    assert r['actual_minutes'] == 37 and r['absent_minutes'] == 443


def test_makeup_restores_coverage_after_reopen_without_reusing_absence():
    old = result(confirmed=True, outings=[(540, 600)])
    again = result(confirmed=False, missing=False, punch=[(540, 1080)], outings=[(540, 600)])
    assert old['absent_minutes'] == 420
    assert again['actual_minutes'] == 480 and again['absent_minutes'] == 0
    assert again['phase'] == 'pending'


@pytest.mark.parametrize('damage', ['minutes', 'unproved', 'missing_intervals', 'extra_value', 'float'])
def test_corrupt_totals_never_become_closed_results(damage):
    c = coverage(work=WORK, outings=[(540, 600)])
    if damage == 'minutes': c['actual_minutes'] = 480
    if damage == 'unproved': c['intervals']['unproved'] = []
    if damage == 'missing_intervals': del c['intervals']['trip']
    if damage == 'extra_value': c['assumed_full_day'] = True
    if damage == 'float': c['actual_minutes'] = 60.0
    with pytest.raises(ValueError, match='结账依据无法核对'):
        calculate(c, missing_punch=True, confirmed=True)


@pytest.mark.parametrize('name', ['missing_punch', 'confirmed', 'punch_exempt'])
def test_flags_must_be_explicit_booleans(name):
    params = dict(missing_punch=True, confirmed=False, punch_exempt=False)
    params[name] = 1
    with pytest.raises(ValueError, match='请明确'):
        calculate(coverage(work=WORK), **params)


def test_boolean_total_does_not_masquerade_as_one_minute():
    c = coverage(work=WORK, outings=[(540, 541)])
    c['actual_minutes'] = True
    with pytest.raises(ValueError, match='结账依据无法核对'):
        calculate(c, missing_punch=True, confirmed=True)


@pytest.mark.parametrize('bad', [None, [], {}, {'intervals': None}])
def test_missing_coverage_must_not_be_interpreted_as_zero_absence(bad):
    with pytest.raises(ValueError, match='结账依据无法核对'):
        calculate(bad, missing_punch=True, confirmed=True)


def test_json_round_trip_and_calculation_do_not_change_original_proof():
    c = json.loads(json.dumps(coverage(work=WORK, outings=[(540, 600)])))
    original = deepcopy(c)
    a = calculate(c, missing_punch=True, confirmed=True)
    b = calculate(c, missing_punch=True, confirmed=True)
    assert a == b and c == original
    a['coverage']['intervals']['work'].clear()
    assert c == original and b['scheduled_minutes'] == 480
