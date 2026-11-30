"""仅在服务器验证核定余额；不代表已接通保存接口或工资。"""
from copy import deepcopy
import pytest
from app.services.annual_balance_review import initial_state, append_event, revision
from app.services.annual_payment_projection import AnnualPaymentError


def source():
    return dict(source_id='original-social', period='2026-11', category='social_insurance', amount='600.00',
                label='十一月公司垫付个人社保', order=0, tax_treatment='contribution_month', tax_source_token='a'*64)


def start(review=True):
    return initial_state(11, [source()], requires_hr_review=review)


def event(action, value, key='one', reference=''):
    return dict(id=key, source_id='original-social', action=action, amount=value, reason='HR核对合成资料', reference=reference)


def apply(state, action, value, key='one', reference=''):
    return append_event(state, event(action, value, key, reference), expected_revision=revision(state))


def test_left_employee_recovery_decision_does_not_mean_money_received():
    old=start(); new=apply(old,'recover','400')
    assert new['balances'][0] == dict(source_id='original-social',remaining='600.00',recoverable='400.00',waived='0.00',received='0.00',payroll_collected='0.00')
    assert old==start() and new['sources']==old['sources']


def test_split_waiver_and_receipt_then_payroll_does_not_collect_twice():
    state=apply(start(),'recover','400')
    state=apply(state,'waive','200','waive')
    state=apply(state,'receipt','150','cash','银行收款凭据001')
    state=apply(state,'payroll_repayment','250','wage','已锁定十二月工资扣回行001')
    r=state['balances'][0]
    assert (r['remaining'],r['recoverable'],r['waived'],r['received'],r['payroll_collected'])==('0.00','0.00','200.00','150.00','250.00')
    assert state['sources']==[source()]
    with pytest.raises(AnnualPaymentError):apply(state,'receipt','0.01','extra','其他收款')


def test_retry_is_once_and_changed_payload_is_refused():
    original=start(); item=event('waive','100'); state=append_event(original,item,expected_revision=revision(original))
    assert append_event(state,item,expected_revision=revision(original))==state
    with pytest.raises(AnnualPaymentError):append_event(state,{**item,'amount':'101'},expected_revision=revision(state))


def test_two_people_with_old_balance_cannot_both_save():
    old=start(); first=apply(old,'waive','500')
    with pytest.raises(AnnualPaymentError,match='已经变化'):
        append_event(first,event('waive','200','other'),expected_revision=revision(old))


@pytest.mark.parametrize('action',['receipt','payroll_repayment'])
def test_unreviewed_or_missing_evidence_cannot_clear_balance(action):
    with pytest.raises(AnnualPaymentError):apply(start(),action,'100',reference='实际凭据')
    with pytest.raises(AnnualPaymentError):apply(start(False),action,'100')


def test_same_receipt_cannot_be_reused_under_new_request_id():
    state=apply(start(False),'receipt','100',reference='实际收款1')
    with pytest.raises(AnnualPaymentError,match='凭据已采用'):
        apply(state,'receipt','100','new','实际收款1')


@pytest.mark.parametrize('value',['0','-1','NaN','Infinity','1.001',True,1.1])
def test_invalid_amounts_refused_without_changing_old_state(value):
    state=start(); before=deepcopy(state)
    with pytest.raises(AnnualPaymentError):apply(state,'waive',value)
    assert state==before


def test_unknown_source_and_duplicate_base_source_are_refused():
    state=start()
    with pytest.raises(AnnualPaymentError):append_event(state,{**event('waive','1'),'source_id':'someone-else'},expected_revision=revision(state))
    with pytest.raises(AnnualPaymentError):initial_state(11,[source(),source()],requires_hr_review=True)


def test_waiver_after_recovery_reduces_uncollected_amount_only():
    state=apply(start(),'recover','600')
    state=apply(state,'receipt','200','cash','实际归还凭据2')
    state=apply(state,'waive','400','waiver')
    assert state['balances'][0]['recoverable']=='0.00' and state['balances'][0]['received']=='200.00'
    assert state['sources'][0]['period']=='2026-11'
