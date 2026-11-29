"""核定旷工的实际公式效果；不自动额外补扣。"""
from decimal import Decimal as D
import pytest
from app.services.absence_payroll import prepare,apply_taxable
from app.services.payroll_calc import SalaryItem,run_payroll,PayrollRuleError


def inputs():
    actual=dict(base_salary=D('21750'),hourly_rate=D('125'),actual_minutes=D(60),
        actual_days=D('0.125'),attendance_factor=D('0.125'),absent_minutes=D(420),absent_days=D('0.875'))
    restored=actual|dict(actual_minutes=D(480),actual_days=D(1),attendance_factor=D(1),absent_minutes=D(0),absent_days=D(0))
    return actual,restored,dict(digest='b'*64,closing_attendance=dict(absent_minutes=420))


@pytest.mark.parametrize('method',['ratio','income','deduction','indirect'])
def test_approved_methods_change_actual_pay_once_and_follow_indirect_references(method):
    fields,restored,attendance=inputs()
    if method=='ratio':items=[SalaryItem('PAY','工资','base_salary * attendance_factor')]
    elif method=='income':items=[SalaryItem('PAY','工资','base_salary - hourly_rate * absent_minutes / 60')]
    elif method=='deduction':items=[SalaryItem('PAY','工资','base_salary'),SalaryItem('ABS','旷工扣款','hourly_rate * absent_minutes / 60',item_type='deduction')]
    else:items=[SalaryItem('REF','折算依据','base_salary * attendance_factor',item_type='statistical'),SalaryItem('PAY','工资','REF')]
    original=run_payroll(items,fields,tax=D(0));proof=prepare(items,fields,restored,attendance)
    assert D(proof['result']['pre_tax_effect'])>0
    checked=apply_taxable(original,proof)
    assert checked.net_pay==original.net_pay
    assert checked.net_pay==(D('2718.75') if method in ('ratio','indirect') else D('20875'))
    assert checked.taxable_income==(D('2718.75') if method in ('ratio','indirect') else D('20875'))


@pytest.mark.parametrize('formula',['base_salary','base_salary + 0 * absent_minutes'])
def test_mentioned_but_ineffective_absence_does_not_pass(formula):
    fields,restored,attendance=inputs()
    with pytest.raises(PayrollRuleError,match='没有实际扣减'):
        prepare([SalaryItem('PAY','工资',formula)],fields,restored,attendance)


def test_two_effective_deduction_channels_are_refused():
    fields,restored,attendance=inputs()
    with pytest.raises(PayrollRuleError,match='重复扣款'):
        prepare([SalaryItem('PAY','工资','base_salary * attendance_factor'),
            SalaryItem('ABS','另扣旷工','hourly_rate * absent_minutes / 60',item_type='deduction')],fields,restored,attendance)


def test_absence_increase_and_overdrawn_wage_are_refused():
    fields,restored,attendance=inputs()
    with pytest.raises(PayrollRuleError,match='反而增加'):
        prepare([SalaryItem('PAY','工资','base_salary + absent_minutes')],fields,restored,attendance)
    with pytest.raises(PayrollRuleError,match='扣款上限'):
        prepare([SalaryItem('PAY','工资','1'),SalaryItem('ABS','扣款','absent_minutes',item_type='deduction')],fields,restored,attendance)
