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
