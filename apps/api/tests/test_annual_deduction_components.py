"""考勤、社保和公积金来源分开，跨月跨年扣回不丢失依据。"""
from decimal import Decimal as D
import pytest
from app.services.annual_deduction_components import allocate_components
from app.services.annual_payment_projection import AnnualPaymentError


def line(source,period,amount,category='attendance',order=0):
    return dict(source_id=source,period=period,amount=amount,category=category,label='合成扣款来源',order=order,
        tax_treatment='attendance_pre_tax' if category=='attendance' else 'contribution_month',tax_source_token='a'*64)


def test_old_attendance_and_advanced_contributions_repay_in_configured_order():
    old=[line('a','2026-11','450'),line('s','2026-11','600','social_insurance',1),line('h','2026-11','200','housing_fund',2)]
    r=allocate_components('2026-12',D('1000'),old,[line('new','2026-12','50')])
    assert [x['applied'] for x in r['applied']]==['450.00','550.00','0.00','0.00']
    assert r['carry_total']=='300.00' and r['remaining_pay']=='0.00'
    assert [x['source_id'] for x in r['outstanding']]==['s','h','new']
    assert r['outstanding'][0]['tax_treatment']=='contribution_month'


def test_cross_year_carry_keeps_original_contribution_month_and_clears_once():
    first=allocate_components('2026-12',D(0),[],[line('s','2026-12','600','social_insurance')])
    second=allocate_components('2027-01',D('1000'),first['outstanding'],[])
    assert second['applied_total']=='600.00' and second['outstanding']==[]
    assert second['applied'][0]['source']['period']=='2026-12'
    third=allocate_components('2027-02',D('1000'),second['outstanding'],[])
    assert third['applied_total']=='0.00'


def test_explicit_zero_is_retained_without_creating_balance():
    r=allocate_components('2026-12',D(0),[],[line('h','2026-12','0','housing_fund')])
    assert r['applied_total']==r['carry_total']=='0.00' and len(r['applied'])==1 and r['outstanding']==[]


@pytest.mark.parametrize('mutation',[
    {'tax_source_token':''},{'tax_treatment':'contribution_month'},{'category':'unknown'},
    {'amount':'NaN'},{'amount':'-1'},{'amount':'0.001'},{'amount':1.1},{'label':''},
    {'order':True},{'period':'2026-13'},{'category':[]},{'tax_treatment':{}},{'source_id':' '},
])
def test_unreliable_sources_are_not_silently_deducted(mutation):
    row=line('a','2026-12','10');row.update(mutation)
    with pytest.raises(AnnualPaymentError):allocate_components('2026-12',D('100'),[],[row])


def test_duplicate_or_future_sources_rejected():
    r=line('same','2026-12','10')
    with pytest.raises(AnnualPaymentError):allocate_components('2026-12',D('100'),[],[r,r])
    with pytest.raises(AnnualPaymentError):allocate_components('2026-12',D('100'),[r],[])
    with pytest.raises(AnnualPaymentError):allocate_components('2027-01',D('100'),[],[r])
