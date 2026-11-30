"""工资退款不补造税前收入，原月份优先及原记录保护的内部检查。"""
from copy import deepcopy
from decimal import Decimal
import pytest
from app.services import annual_recovery_core as old
from app.services.annual_recovery_recheck import append_event
from app.services.annual_recovery_refund_plan import plan
from app.services.annual_recovery_allocation import allocate
from app.services.annual_payment_projection import AnnualPaymentError


def book(key='one',due='70',month='2026-11'):
    c=old.candidate(11,2026,'100','200','a'*64,source_id='wage:'+key,source_overpayment='100',original_period=month)
    return old.register(c,expected_source_revision='a'*64,receivable_amount=due,locked_through='2026-11',
        effective_period='2026-12',request_key=key,reason='合成核定',verification_basis='税款与缴费分别核定')


def refund_book():
    state=book()
    for event in [dict(id='cash',action='receipt',amount='60',period='2026-12',reason='实际归还',reference='凭据1'),
        dict(id='review',action='recheck',amount='40',period='2027-01',reason='补齐资料重新核对',reference='税费差额分别核对',locked_through='2026-12',
            basis=dict(employee_id=11,year=2026,source_id='wage:one',original_period='2026-11',annual_entitlement='140',annual_paid='200',
                gross_overpayment='60',source_overpayment='60',source_revision='b'*64))]:
        state=append_event(state,event,expected_revision=old.revision(state),current_source_revision='a'*64 if event['action']=='receipt' else 'b'*64)
    return state


def debt(key,month,amount):
    return dict(source_id=key,period=month,category='social_insurance',amount=amount,
        label='原缴费待扣',order=0,tax_treatment='contribution_month',tax_source_token='c'*64)


def test_zero_regular_wage_still_returns_all_twenty_without_changing_original_cash():
    state=refund_book();before=deepcopy(state)
    result=plan('2027-01',11,'0',[],[],[state])
    assert result['annual_refund_total']=='20.00' and result['combined']['remaining_pay']=='20.00'
    assert result['combined']['applied_total']=='0.00' and result['original_available']=='0.00'
    assert state==before and state['balance']['received']=='60.00'
    assert result['annual_refunds'][0]['expected_revision']==old.revision(state)


def test_twenty_refund_offsets_original_thirty_debt_with_separate_remaining_ten():
    original=[debt('si','2026-12','30.00')];before=deepcopy(original)
    result=plan('2027-01',11,'0',original,[],[refund_book()])
    assert result['annual_refund_total']=='20.00' and result['combined']['ordinary']['applied_total']=='20.00'
    assert result['combined']['ordinary']['outstanding'][0]['amount']=='10.00'
    assert result['combined']['remaining_pay']=='0.00' and original==before
    assert result['combined']['ordinary']['applied'][0]['source']['tax_source_token']=='c'*64


def test_refund_old_debts_and_another_recovery_conserve_pay_and_follow_month_order():
    states=[refund_book(),book('other','40','2026-11')]
    original=[debt('old','2026-11','50.00')];current=[debt('now','2027-01','20.00')]
    before=deepcopy((states,original,current))
    result=plan('2027-01',11,'100',original,current,states);combined=result['combined']
    assert combined['ordinary']['applied_total']=='70.00' and combined['annual_recovery_total']=='40.00'
    assert combined['remaining_pay']=='10.00' and combined['annual_recoveries'][0]['registration_id']=='other'
    assert Decimal(result['original_available'])+Decimal(result['annual_refund_total'])==Decimal(combined['applied_total'])+Decimal(combined['remaining_pay'])
    assert (states,original,current)==before


def test_later_recheck_increase_only_collects_new_effective_balance():
    state=refund_book()
    refund=dict(id='refund',action='payroll_refund',amount='20',period='2027-01',reason='锁定工资退还',reference='工资2027-01')
    state=append_event(state,refund,expected_revision=old.revision(state),current_source_revision='b'*64)
    change=deepcopy(state['events'][1]);change.update(id='raise',amount='55',period='2027-02',locked_through='2027-01');change['basis']['source_revision']='c'*64
    state=append_event(state,change,expected_revision=old.revision(state),current_source_revision='c'*64)
    result=plan('2027-02',11,'100',[],[],[state])
    assert result['annual_refund_total']=='0.00' and result['combined']['annual_recovery_total']=='15.00'
    assert result['combined']['remaining_pay']=='85.00'


def test_old_history_allocation_remains_identical_without_new_review():
    state=book();original=[debt('si','2026-11','20.00')]
    previous=allocate('2027-01',11,'100',original,[],[state])
    result=plan('2027-01',11,'100',original,[],[state])
    assert result['combined']==previous and result['annual_refunds']==[]
    assert result['annual_refund_total']=='0.00'


@pytest.mark.parametrize('damage',['state','employee','duplicate','old_period','negative_pay','missing_pay','overflow'])
def test_unclear_refund_or_debt_cannot_be_treated_as_zero(damage):
    states=[refund_book()];employee=11;original=[];pay='100'
    if damage=='state':states[0]['balance']['refund_due']='21.00'
    elif damage=='employee':employee=12
    elif damage=='duplicate':states.append(deepcopy(states[0]))
    elif damage=='old_period':original=[debt('bad','2027-01','1.00')]
    elif damage=='negative_pay':pay='-1'
    elif damage=='missing_pay':pay=''
    else:pay='999999999999.99'
    before=deepcopy((states,original))
    with pytest.raises(AnnualPaymentError):plan('2027-01',employee,pay,original,[],states)
    assert (states,original)==before
