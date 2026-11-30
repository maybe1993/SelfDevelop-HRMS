"""仅统计合计可直接引用年度金额，实际收入及扣款只采用一次。"""
import pytest
from app.services.payroll_calc import SalaryItem
from app.services.annual_payroll import annual_item
from app.services.annual_payment_projection import AnnualPaymentError


@pytest.mark.parametrize('field,kind',[('annual_payment','income'),('annual_prior_repayment','deduction')])
@pytest.mark.parametrize('formula',['SOURCE + base_salary','FIELD + base_salary'])
def test_statistical_total_can_reference_item_or_field(field,kind,formula):
    source=SalaryItem(code='SOURCE',name='合成金额',formula=field,item_type=kind)
    total=SalaryItem(code='TOTAL',name='仅统计合计',formula=formula.replace('FIELD',field),item_type='statistical')
    assert annual_item([source,total],field,kind,'合成金额').code=='SOURCE'


@pytest.mark.parametrize('formula',['annual_payment','SOURCE + base_salary'])
def test_second_income_cannot_repeat_annual_payment(formula):
    source=SalaryItem(code='SOURCE',name='合成年度款',formula='annual_payment',item_type='income')
    duplicate=SalaryItem(code='DUPLICATE',name='重复收入',formula=formula,item_type='income')
    with pytest.raises(AnnualPaymentError):annual_item([source,duplicate],'annual_payment','income','年度款')


@pytest.mark.parametrize('change',[dict(formula='annual_recovery_refund'),dict(item_type='income'),dict(allow_negative=False)])
def test_refund_is_negative_deduction_not_new_taxable_income(change):
    from dataclasses import replace
    from app.services.annual_payroll import refund_item
    item=SalaryItem(code='RETURN',name='年度多收款本期退还',formula='-annual_recovery_refund',item_type='deduction',allow_negative=True)
    with pytest.raises(AnnualPaymentError):refund_item([replace(item,**change)])


def test_refund_statistical_total_allowed_but_any_indirect_money_reuse_refused():
    from app.services.annual_payroll import refund_item
    item=SalaryItem(code='RETURN',name='年度多收款本期退还',formula='-annual_recovery_refund',item_type='deduction',allow_negative=True)
    total=SalaryItem(code='DISPLAY',name='退还说明',formula='annual_recovery_refund',item_type='statistical')
    refund_item([item,total])
    for kind in ['income','deduction']:
        with pytest.raises(AnnualPaymentError):refund_item([item,total,SalaryItem(code='DUP',name='重复采用',formula='DISPLAY',item_type=kind)])
