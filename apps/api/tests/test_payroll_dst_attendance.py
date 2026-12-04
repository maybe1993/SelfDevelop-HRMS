"""固定工资日折算的纯边界；真实工资接口另行核对。"""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.services.payroll_dst_attendance import POLICY, contribution, day_fraction
from app.services.payroll_inputs import aggregate_attendance, build_payroll_fields
from app.services.payroll_insurance import PayrollBasisError
from app.services.payroll_employment import period_fields
from app.services.payroll_rate_segments import salary_basis, apply_segments
from app.services.payroll_calc import SalaryItem, run_payroll
from app.services.secondment import Segment
from app.services.secondment_payroll import _automatic, _fixed_weights
from tests.test_payroll_inputs import Profile


def row(expected, actual, *, day=date(2026,11,1), standard=480, modern=True):
    start = datetime(2026,11,1,tzinfo=timezone.utc)
    return SimpleNamespace(work_date=day, standard_minutes=standard, actual_minutes=actual,
        workday_ot_minutes=0, restday_ot_minutes=0, holiday_ot_minutes=0, late_minutes=0,
        early_leave_minutes=0, leave_minutes=0, is_absent=False, is_missing_punch=False,
        normal_time_basis=dict(policy='daily-elapsed-time-v1', standard_minutes=standard,
            local_timezone='not-used-for-historical-payroll',
            planned_utc_intervals=[[start.isoformat(),(start+timedelta(minutes=expected)).isoformat()]]
                if expected else []) if modern else None)


def fields(rows):
    return build_payroll_fields(profile=Profile(monthly_salary=D('8700')),
                               attendance=aggregate_attendance(rows),period='2026-11')


@pytest.mark.parametrize('expected,actual,fraction', [(420,420,'1'),(540,540,'1'),
    (420,210,'.5'),(540,270,'.5'),(480,240,'.5'),(540,600,'1'),(420,0,'0')])
def test_full_or_partial_day_uses_saved_real_expected_length(expected,actual,fraction):
    source = row(expected,actual)
    before = deepcopy(vars(source))
    result = fields([source])
    assert result['attendance_factor'] == D(fraction).quantize(D('.0001'))
    assert result['actual_days'] == D(fraction)
    assert result['actual_minutes'] == actual
    assert result['total_ot_minutes'] == result['total_ot_pay'] == 0
    assert vars(source) == before


def test_ninth_hour_does_not_replace_another_day_half_absence():
    result = fields([row(540,540),row(480,240,day=date(2026,11,2))])
    assert result['actual_minutes'] == 780
    assert result['actual_days'] == D('1.5') and result['attendance_factor'] == D('.7500')
    assert result['base_salary']*result['attendance_factor'] == D('6525')
    assert result['actual_minutes']/60*result['hourly_rate'] == D('650')


def test_different_agreed_shift_lengths_keep_each_day_fraction():
    result = fields([row(240,120,standard=240),row(540,540,day=date(2026,11,2))])
    assert result['actual_days'] == D('1.5')
    # 沿用原工资方案按约定标准分钟汇总系数，不额外改变短班的权重。
    assert result['attendance_factor'] == D('.8333')


def test_cross_month_period_uses_same_fixed_salary_fraction_and_original_calendar_cap():
    agg = aggregate_attendance([row(540,540,day=date(2026,10,31)),row(480,240)])
    employee = SimpleNamespace(hire_date=datetime(2026,1,1,tzinfo=timezone.utc),leave_date=None,last_pay_date=None)
    window = SimpleNamespace(start=date(2026,10,26),end=date(2026,11,25),basis={'explicit':True})
    result = period_fields(Profile(monthly_salary=D('8700')),agg,'2026-11',employee,window)
    assert result['calendar_days'] == 31
    assert result['attendance_factor'] == D('.7500') and result['actual_days'] == D('1.5')


@pytest.mark.parametrize('damage', ['missing','overlap','naive','wrong_standard','version','version_without_plan'])
def test_unreliable_historical_expected_length_does_not_use_current_timezone(damage):
    source = row(420,210)
    proof = source.normal_time_basis
    if damage == 'missing': proof.pop('planned_utc_intervals')
    elif damage == 'overlap': proof['planned_utc_intervals'] *= 2
    elif damage == 'naive': proof['planned_utc_intervals'] = [['2026-11-01T00:00:00','2026-11-01T07:00:00']]
    elif damage == 'wrong_standard': proof['standard_minutes'] = 420
    else:
        proof['policy'] = 'unknown'
        if damage == 'version_without_plan': proof.pop('planned_utc_intervals')
    with pytest.raises(PayrollBasisError): fields([source])


def test_legacy_rows_keep_old_fields_and_restore_only_confirmed_current_day_parts():
    legacy = aggregate_attendance([row(420,420,modern=False)])
    assert legacy.fixed_salary is None
    assert build_payroll_fields(profile=Profile(),attendance=legacy,period='2026-11')['attendance_factor'] == D('.8750')
    part = contribution(480,210,D('.5'),D(0),240,240)
    assert part.restored('absence').minutes == 480 and part.restored('absence').days == 1
    assert part.restored('all').minutes == 480 and part.restored('all').days == 1
    assert part.restored('absence').restored('all').minutes == 480
    assert part.restored('all').restored('absence').minutes == 480


@pytest.mark.parametrize('half_before_raise',[True,False])
def test_same_half_day_uses_salary_on_that_day_but_keeps_reference_monthly_base(half_before_raise):
    first, second = row(540,270 if half_before_raise else 540), row(480,480 if half_before_raise else 240,day=date(2026,11,2))
    employee = SimpleNamespace(hire_date=datetime(2026,1,1,tzinfo=timezone.utc),leave_date=None,last_pay_date=None)
    profiles = [SimpleNamespace(id=i+1,effective_from=day,status='active',monthly_salary=salary,annual_salary=None)
        for i,(day,salary) in enumerate([(date(2026,1,1),D('8700')),(date(2026,11,2),D('17400'))])]
    basis = salary_basis(employee,profiles,[first,second],date(2026,11,1),date(2026,11,30))
    assert basis['fixed_salary_attendance']['policy'] == POLICY
    result = apply_segments(fields([first,second]),basis)
    assert result['base_salary'] == D('13050') and result['attendance_factor'] == D('.7500')
    paid = run_payroll([SalaryItem('BASE','按出勤固定工资','base_salary * attendance_factor','income')],result)
    assert paid.gross_pay == D('10875' if half_before_raise else '8700')


def test_new_ratio_allocation_uses_day_fraction_but_old_or_pure_fixed_keeps_day_count():
    first,second = row(540,540),row(480,240,day=date(2026,11,2))
    ranges = [Segment(1,first.work_date,first.work_date),Segment(2,second.work_date,second.work_date)]
    daily = [(r.work_date,aggregate_attendance([r]),{'monthly':'8700'}) for r in (first,second)]
    modern = {'fixed_salary_attendance':{'policy':POLICY}}
    assert _fixed_weights(modern,ranges,daily,attendance_ratio=True) == [D('8700'),D('4350')]
    assert _fixed_weights(modern,ranges,daily) == [D('8700'),D('8700')]
    assert _fixed_weights({},ranges,daily,attendance_ratio=True) == [D('8700'),D('8700')]
    ratio_item = SimpleNamespace(item_type='income',formula_used='base_salary * attendance_factor',amount=D('6525'))
    assert _automatic(ratio_item,SimpleNamespace(salary_rate_basis=modern),ranges,daily) == [D('4350'),D('2175')]
    assert _automatic(ratio_item,SimpleNamespace(salary_rate_basis={}),ranges,daily) == [D('3262.50'),D('3262.50')]
