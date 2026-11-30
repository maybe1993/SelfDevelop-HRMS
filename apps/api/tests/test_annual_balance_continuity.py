"""分次、跨年和清零后逐项历史仍保留；不改原来源或旧工资。"""
from copy import deepcopy
from decimal import Decimal as D
from types import SimpleNamespace as N
import pytest
from app.services.annual_deduction_components import allocate_components
from app.services.annual_balance_store import replay
from app.services.annual_payment_projection import AnnualPaymentError


def source(sid='old',period='2026-11',value='600.00'):
    return dict(source_id=sid,period=period,category='social_insurance',amount=value,label='合成公司垫付个人社保',order=0,tax_treatment='contribution_month',tax_source_token='a'*64)


def anchor(period,available,old,current):
    allocation=allocate_components(period,D(available),old,current)
    return N(period=period,applied_deductions=D(allocation['applied_total']),carry_balance=D(allocation['carry_total']),basis={'sources':{'kind':'annual-payroll-live-v1','allocation':allocation}})


def event(action,amount,key,reference=''):
    return N(event=dict(id=key,source_id='old',action=action,amount=amount,reason='隔离核对',reference=reference))


def reviewed():
    first=anchor('2026-11','0',[],[source()])
    state,remaining=replay(11,first,[event('recover','600','recover'),event('waive','100','waive'),event('receipt','100','receipt','合成凭据1')])
    return state,remaining


def test_partial_then_cross_year_then_full_payment_keeps_every_total():
    original,old=reviewed();before=deepcopy(original)
    second=anchor('2026-12','150',old,[source('new','2026-12','200.00')])
    state,remaining=replay(11,second,[],previous=original)
    assert original==before
    assert state['sources'][0]['amount']=='600.00'
    assert state['balances'][0]==dict(source_id='old',remaining='250.00',recoverable='250.00',waived='100.00',received='100.00',payroll_collected='150.00')
    assert len(state['events'])==3
    third=anchor('2027-01','100',remaining,[])
    state,remaining=replay(11,third,[event('receipt','50','later-receipt','合成凭据2')],previous=state)
    assert state['balances'][0]==dict(source_id='old',remaining='100.00',recoverable='100.00',waived='100.00',received='150.00',payroll_collected='250.00')
    fourth=anchor('2027-02','300',remaining,[])
    state,remaining=replay(11,fourth,[],previous=state)
    assert remaining==[] and all(r['remaining']=='0.00'for r in state['balances'])
    assert state['balances'][0]['payroll_collected']=='350.00' and len(state['events'])==4
    assert state['balances'][1]['payroll_collected']=='200.00'


def test_current_month_direct_deduction_is_not_later_debt_collection():
    state,remaining=replay(11,anchor('2026-11','200',[],[source()]),[])
    assert state['sources'][0]['amount']==state['balances'][0]['remaining']=='400.00'
    assert state['balances'][0]['payroll_collected']=='0.00'
    paid,_=replay(11,anchor('2026-11','600',[],[source()]),[])
    assert paid['balances']==[]


def test_opening_debt_keeps_original_amount_and_first_wage_collection():
    state,_=replay(11,anchor('2026-12','100',[source()],[]),[])
    assert state['sources'][0]['amount']=='600.00'
    assert state['balances'][0]['remaining']=='500.00' and state['balances'][0]['payroll_collected']=='100.00'


@pytest.mark.parametrize('damage',['amount','label','missing','duplicate','overpay','negative','nan','number','outstanding','total','old_unknown'])
def test_wrong_next_wage_source_is_refused_without_changing_previous(damage):
    previous,old=reviewed();saved=deepcopy(previous)
    row=anchor('2026-12','150',old,[]);data=row.basis['sources']['allocation']
    if damage=='amount':data['applied'][0]['source']['amount']='401.00'
    elif damage=='label':data['applied'][0]['source']['label']='其他扣款'
    elif damage=='missing':data['applied']=[]
    elif damage=='duplicate':data['applied'].append(deepcopy(data['applied'][0]))
    elif damage=='overpay':data['applied'][0]['applied']='401.00'
    elif damage=='negative':data['applied'][0]['applied']='-1.00'
    elif damage=='nan':data['applied'][0]['applied']='NaN'
    elif damage=='number':data['applied'][0]['applied']=150
    elif damage=='outstanding':data['outstanding'][0]['amount']='251.00'
    elif damage=='total':data['applied_total']='151.00'
    elif damage=='old_unknown':data['applied'][0]['source']['source_id']='unknown'
    with pytest.raises(AnnualPaymentError):replay(11,row,[],previous=previous)
    assert previous==saved
