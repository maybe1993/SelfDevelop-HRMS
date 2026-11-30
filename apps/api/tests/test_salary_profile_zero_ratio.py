"""年薪月发比例的有效零值，必须传入真实工资公式，不能当作未填写。"""
from decimal import Decimal as D
from types import SimpleNamespace
import pytest
from app.services.payroll_inputs import MonthlyAttendance, build_payroll_fields
from app.services.payroll_calc import SalaryItem, run_payroll


@pytest.mark.parametrize('ratio,expected',[
    pytest.param(D('0'),D('0'),id='decimal-zero'),
    pytest.param(0,D('0'),id='integer-zero'),
    pytest.param(0.0,D('0'),id='float-zero'),
    pytest.param('0',D('0'),id='string-zero'),
    pytest.param(None,D('10000'),id='missing-default'),
    pytest.param(D('0.5'),D('5000'),id='half-share'),
    pytest.param(D('1'),D('10000'),id='full-share'),
])
def test_configured_annual_monthly_share_reaches_payroll_formula(ratio,expected):
    profile=SimpleNamespace(monthly_salary=None,annual_salary=D('120000'),
        annual_payout_mode='bimonthly',monthly_payout_ratio=ratio)
    fields=build_payroll_fields(profile=profile,period='2026-11',
        attendance=MonthlyAttendance(scheduled_days=20,standard_minutes=9600,actual_minutes=9600))
    assert fields['base_salary']==expected
    result=run_payroll([SalaryItem(code='BASE',name='合成基本工资',
        formula='base_salary * attendance_factor',item_type='income')],fields)
    assert result.gross_pay==expected


def test_full_monthly_annual_mode_is_not_changed_by_partial_payment_ratio():
    profile=SimpleNamespace(monthly_salary=None,annual_salary=D('120000'),
        annual_payout_mode='monthly',monthly_payout_ratio=D('0'))
    fields=build_payroll_fields(profile=profile,attendance=MonthlyAttendance(),period='2026-11')
    assert fields['base_salary']==D('10000')
