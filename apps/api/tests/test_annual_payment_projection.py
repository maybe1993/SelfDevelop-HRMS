"""年度来源及已确认的离职结清、扣款结转规则。"""
from datetime import date, datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace as N
import pytest
from app.services.annual_payment_projection import year_entitlement, scheduled_amount, settle_deductions, AnnualPaymentError


def employee(hire='2026-01-01', leave=None, status='active'):
    return N(hire_date=datetime.fromisoformat(hire).replace(tzinfo=timezone.utc) if hire else None,
             leave_date=datetime.fromisoformat(leave).replace(tzinfo=timezone.utc) if leave else None, status=status)


def profile(id=1, effective='2026-01-01', annual='120000', monthly=None, mode='quarterly', ratio='1'):
    return N(id=id, effective_from=date.fromisoformat(effective), annual_salary=D(annual) if annual is not None else None,
             monthly_salary=D(monthly) if monthly is not None else None, annual_payout_mode=mode,
             monthly_payout_ratio=D(ratio), status='active', currency='CNY')


def test_year_components_keep_monthly_and_concentrated_separate():
    r=year_entitlement(employee(),[profile(mode='bimonthly',ratio='.4')],2026)
    assert (r['annual_total'],r['regular_total'],r['concentrated_total'])==(D('120000'),D('48000'),D('72000'))


def test_mid_year_raise_changes_only_earned_segments():
    r=year_entitlement(employee(),[profile(),profile(2,'2026-07-01','240000')],2026)
    assert r['concentrated_total']==180000 and len(r['sources'])==2


def test_same_date_latest_id_and_monthly_salary_priority():
    r=year_entitlement(employee(),[profile(1),profile(2,annual='240000'),profile(3,'2026-07-01',monthly='20000')],2026)
    assert r['annual_total']==120000 and r['sources'][0]['profile_id']==2
    assert r['months'][7]['annual']==0


def test_mid_month_hire_and_leave_include_last_day():
    r=year_entitlement(employee('2026-01-16','2026-01-31','left'),[profile()],2026)
    assert r['concentrated_total']==D('5161.29')


def test_leap_year_partial_month():
    r=year_entitlement(employee('2024-02-15','2024-02-29','left'),[profile(effective='2024-01-01')],2024)
    assert r['concentrated_total']==D('5172.41')


def test_zero_ratio_and_explicit_zero():
    assert year_entitlement(employee(),[profile(mode='bimonthly',ratio='0')],2026)['concentrated_total']==120000
    assert year_entitlement(employee(),[profile(annual='0')],2026)['annual_total']==0
    assert year_entitlement(employee(),[profile(mode='monthly',ratio='0')],2026)['concentrated_total']==0


@pytest.mark.parametrize('emp,profiles',[(employee(hire=None),[profile()]),(employee(status='left'),[profile()]),
    (employee(),[profile(effective='2026-02-01')]),(employee('2026-02-01','2026-01-01','left'),[profile()]),
    (employee(),[profile(annual=None)]),(employee(),[profile(mode='unknown')]),(employee(),[profile(mode='bimonthly',ratio='1.1')])])
def test_missing_or_unreliable_sources_are_not_zero(emp,profiles):
    with pytest.raises(AnnualPaymentError): year_entitlement(emp,profiles,2026)


def test_custom_schedule_uses_cumulative_target_and_paid_amount():
    ratios=[(2,D('.1')),(5,D('.2')),(11,D('.7'))]
    assert scheduled_amount(D('120000'),ratios,1,D(0))==0
    assert scheduled_amount(D('120000'),ratios,5,D('12000'))==24000
    assert scheduled_amount(D('120000'),ratios,11,D('36000'))==84000
    assert scheduled_amount(D('120000'),ratios,11,D('120000'))==0


def test_leave_month_settles_before_configured_month():
    assert scheduled_amount(D('5161.29'),[(12,D(1))],1,D(0),leaving_month=1)==D('5161.29')


def test_overpaid_and_missed_last_month_require_adjustment_or_plan():
    with pytest.raises(AnnualPaymentError): scheduled_amount(D('100'),[(6,D(1))],6,D('101'))
    with pytest.raises(AnnualPaymentError): scheduled_amount(D('100'),[(6,D(1))],7,D('0'))


def test_deductions_roll_forward_then_clear_once_pay_is_available():
    first=settle_deductions(D(0),D('450'),D(0))
    assert first['applied']==0 and first['carry']==450
    second=settle_deductions(D('300'),D('100'),first['carry'])
    assert second['prior_applied']==300 and second['current_applied']==0 and second['carry']==250
    third=settle_deductions(D('1000'),D('50'),second['carry'])
    assert third['applied']==300 and third['carry']==0 and third['remaining_pay']==700


@pytest.mark.parametrize('values',[(D('-1'),D(0),D(0)),(D(1),D('NaN'),D(0)),(D(1),D(0),D('.001'))])
def test_unreliable_deduction_values_rejected(values):
    with pytest.raises(AnnualPaymentError): settle_deductions(*values)
