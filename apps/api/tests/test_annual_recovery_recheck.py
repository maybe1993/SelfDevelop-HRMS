"""重新核定保留旧收款，超收经后续工资退还；不替代接口及角色验收。"""
from copy import deepcopy
from decimal import Decimal
import pytest
from app.services import annual_recovery_core as old
from app.services import annual_recovery_recheck as review
from app.services.annual_payment_projection import AnnualPaymentError


def book(key='first', employee=11, period='2026-11'):
    candidate=old.candidate(employee,2026,'100','200','a'*64,source_id='wage:'+key,
        source_overpayment='100',original_period=period)
    return old.register(candidate,expected_source_revision='a'*64,receivable_amount='70',
        locked_through='2026-11',effective_period='2026-12',request_key=key,
        reason='合成年度款核对',verification_basis='分别核对税款和个人缴费后核定七十元')


def event(key='cash', action='receipt', amount='60', period='2026-12', reference='合成归还凭据'):
    return dict(id=key,action=action,amount=amount,period=period,reason='合成收退款核对',reference=reference)


def recheck(key='recheck',amount='40',period='2027-01',source='b'*64,source_amount='60',earned='140',paid='200',through='2026-12'):
    return event(key,'recheck',amount,period,'已分别核对税款及个人缴费差额') | dict(locked_through=through,
        basis=dict(employee_id=11,year=2026,source_id='wage:first',original_period='2026-11',
            annual_entitlement=earned,annual_paid=paid,gross_overpayment=format(max(Decimal(0),Decimal(paid)-Decimal(earned)),'.2f'),
            source_overpayment=source_amount,source_revision=source))


def apply(state,value,source=None):
    token=source or (value['basis']['source_revision'] if value['action']=='recheck' else review.effective_registration(state)['source_revision'])
    return review.append_event(state,value,expected_revision=old.revision(state),current_source_revision=token)


def overpaid():return apply(apply(book(),event()),recheck())


def test_sixty_received_then_recheck_forty_then_twenty_refund_preserves_originals():
    original=book();cash=apply(original,event());saved=deepcopy(cash)
    checked=apply(cash,recheck())
    assert cash==saved and checked['registration']==original['registration']
    assert checked['events'][0]==cash['events'][0] and checked['status']=='refund_due'
    assert checked['balance']==dict(remaining='0.00',received='60.00',payroll_collected='0.00',cancelled='0.00',payroll_refunded='0.00',refund_due='20.00')
    assert checked['registration']['receivable_amount']=='70.00'
    assert review.effective_registration(checked)['receivable_amount']=='40.00'
    due=review.payroll_returns('2027-01',11,[checked])
    assert due==[dict(registration_id='first',original_period='2026-11',expected_revision=old.revision(checked),refund_before='20.00',amount='20.00',refund_after='0.00')]
    refunded=apply(checked,event('refund','payroll_refund','20','2027-01','工资2027-01'))
    assert refunded['status']=='settled' and refunded['balance']['received']=='60.00'
    assert refunded['balance']['payroll_refunded']=='20.00' and refunded['balance']['refund_due']=='0.00'
    assert refunded['events'][:2]==checked['events'] and review.payroll_returns('2027-02',11,[refunded])==[]
    assert review.replay(refunded['registration'],refunded['events'])==refunded


def test_cash_and_old_wage_both_count_as_received_without_rewriting_locked_wage():
    state=apply(book(),event(amount='10'))
    state=apply(state,event('wage','payroll_repayment','50',reference='工资2026-12'))
    state=apply(state,recheck())
    assert state['balance']['received']=='10.00' and state['balance']['payroll_collected']=='50.00'
    assert state['balance']['refund_due']=='20.00' and state['used_by_wages']==['工资2026-12']
    assert state['events'][1]['amount']=='50.00'


def test_partial_refund_then_lower_review_only_returns_remaining_excess():
    state=apply(overpaid(),event('first-refund','payroll_refund','5','2027-01','工资2027-01'))
    assert state['balance']['refund_due']=='15.00'
    state=apply(state,recheck('lower','30','2027-02','c'*64,through='2027-01'))
    assert state['balance']['refund_due']=='25.00' and state['balance']['payroll_refunded']=='5.00'
    state=apply(state,event('second-refund','payroll_refund','25','2027-02','工资2027-02'))
    assert state['balance']['payroll_refunded']=='30.00' and state['status']=='settled'


def test_new_increase_after_refund_uses_net_received_not_original_cash_again():
    state=apply(overpaid(),event('refund','payroll_refund','20','2027-01','工资2027-01'))
    state=apply(state,recheck('higher','55','2027-02','c'*64,through='2027-01'))
    assert state['balance']['remaining']=='15.00' and state['balance']['refund_due']=='0.00'
    state=apply(state,event('collect','payroll_repayment','15','2027-02','工资2027-02'))
    assert state['status']=='settled' and state['balance']['received']=='60.00'
    assert state['balance']['payroll_collected']=='15.00' and state['balance']['payroll_refunded']=='20.00'


def test_now_no_overpayment_can_be_reviewed_as_zero_and_all_cash_returned():
    state=apply(apply(book(),event()),recheck(amount='0',source_amount='0',earned='210'))
    assert review.effective_registration(state)['gross_overpayment']=='0.00'
    assert state['balance']['refund_due']=='60.00' and state['registration']['gross_overpayment']=='100.00'
    state=apply(state,event('refund','payroll_refund','60','2027-01','工资2027-01'))
    assert state['status']=='settled' and state['balance']['received']=='60.00'


@pytest.mark.parametrize('events', [[],[event(amount='20')],[event('zero','payroll_repayment','0',reference='工资2026-12')],
    [event('cancel','cancel','0',reference='')],[event(amount='20'),event('wage','payroll_repayment','50',reference='工资2026-12')]])
def test_unchanged_old_history_has_exact_same_state_and_revision(events):
    registration=book()['registration']
    previous=old.replay(registration,events);current=review.replay(registration,events)
    assert current==previous and old.revision(current)==old.revision(previous)
    assert 'format' not in current and 'refund_due' not in current['balance']


def test_changed_source_must_be_rechecked_not_forced_into_old_receipt():
    state=apply(book(),event());saved=deepcopy(state)
    with pytest.raises(AnnualPaymentError):apply(state,event('second',amount='1',reference='另一凭据'),source='b'*64)
    assert state==saved
    checked=apply(state,recheck())
    with pytest.raises(AnnualPaymentError):apply(checked,event('refund','payroll_refund','20','2027-01','工资2027-01'),source='a'*64)


def test_same_recheck_or_refund_retry_is_idempotent_but_changed_content_is_refused():
    checked=overpaid();value=recheck()
    assert review.append_event(checked,value,expected_revision='old',current_source_revision='c'*64)==checked
    with pytest.raises(AnnualPaymentError):apply(checked,value|{'amount':'39'})
    refund=event('refund','payroll_refund','20','2027-01','工资2027-01');state=apply(checked,refund)
    assert review.append_event(state,refund,expected_revision='old',current_source_revision='c'*64)==state
    with pytest.raises(AnnualPaymentError):apply(state,refund|{'amount':'19'})


@pytest.mark.parametrize('change', [dict(amount='61'),dict(amount=''),dict(amount=True),dict(amount='40.001'),
    dict(period='2026-12'),dict(locked_through='2027-01'),dict(locked_through='2026-10'),
    dict(reason=''),dict(reference='***'),dict(extra='untrusted')])
def test_recheck_requires_actual_amount_reason_evidence_and_later_unlocked_period(change):
    state=apply(book(),event());saved=deepcopy(state)
    with pytest.raises(AnnualPaymentError):apply(state,recheck()|change)
    assert state==saved


@pytest.mark.parametrize('change', [dict(employee_id=12),dict(employee_id=True),dict(year=2025),dict(year=True),
    dict(source_id='other-wage'),dict(original_period='2026-10'),dict(source_revision='wrong'),
    dict(gross_overpayment='100'),dict(source_overpayment='61'),dict(annual_paid='190'),dict(extra='untrusted')])
def test_cannot_move_original_source_or_accept_inconsistent_recheck_basis(change):
    value=recheck();value['basis'].update(change)
    with pytest.raises(AnnualPaymentError):apply(apply(book(),event()),value)


@pytest.mark.parametrize('value', [event('refund','payroll_refund','0','2027-01','工资2027-01'),
    event('refund','payroll_refund','20.01','2027-01','工资2027-01'),event('refund','payroll_refund','1','2026-12','工资2026-12'),
    event('refund','payroll_refund','1','2027-01',''),event('cash','receipt','1','2027-01','其他归还'),
    event('cancel','cancel','0','2027-01','')])
def test_excess_refund_missing_basis_cash_during_refund_or_cancel_used_history_are_refused(value):
    state=overpaid();saved=deepcopy(state)
    with pytest.raises(AnnualPaymentError):apply(state,value)
    assert state==saved


def test_refund_cannot_start_without_review_and_same_wage_cannot_collect_then_refund():
    with pytest.raises(AnnualPaymentError):apply(apply(book(),event()),event('refund','payroll_refund','1','2027-01','工资2027-01'))
    used=apply(book(),event('collect','payroll_repayment','60',reference='工资2026-12'))
    checked=apply(used,recheck(period='2026-12',through='2026-11'))
    with pytest.raises(AnnualPaymentError):apply(checked,event('refund','payroll_refund','20','2026-12','工资2026-12'))
    void=apply(book(),event('cancel','cancel','0',reference=''))
    with pytest.raises(AnnualPaymentError):apply(void,recheck())


@pytest.mark.parametrize('damage',['balance','assessment','header','event','duplicate','old_revision','source'])
def test_corrupt_state_stale_form_or_changed_source_cannot_append(damage):
    state=overpaid();expected=old.revision(state);source='b'*64
    if damage=='balance':state['balance']['refund_due']='21.00'
    elif damage=='assessment':state['assessment']['receivable_amount']='39.00'
    elif damage=='header':state['registration']['receivable_amount']='60.00'
    elif damage=='event':state['events'][1]['amount']='39.00'
    elif damage=='duplicate':state['events'].append(deepcopy(state['events'][0]))
    elif damage=='old_revision':expected='stale'
    elif damage=='source':source='c'*64
    before=deepcopy(state)
    with pytest.raises(AnnualPaymentError):review.append_event(state,event('refund','payroll_refund','20','2027-01','工资2027-01'),expected_revision=expected,current_source_revision=source)
    assert state==before


def test_refund_list_is_chronological_and_not_capped_by_regular_monthly_wage():
    first=overpaid();second=deepcopy(first)
    second['registration']['id']='second';second['registration']['source_id']='wage:second';second['registration']['original_period']='2026-10'
    second['events'][1]['basis']['source_id']='wage:second';second['events'][1]['basis']['original_period']='2026-10'
    second=review.replay(second['registration'],second['events'])
    rows=review.payroll_returns('2027-01',11,[first,second])
    assert [r['registration_id'] for r in rows]==['second','first']
    assert sum(Decimal(r['amount']) for r in rows)==Decimal('40.00')


@pytest.mark.parametrize('damage',['duplicate_id','duplicate_source','wrong_employee','corrupt','missing','future_event','not_list'])
def test_invalid_refund_list_is_not_silently_treated_as_zero(damage):
    rows=[overpaid()]
    if damage=='duplicate_id':rows.append(deepcopy(rows[0]))
    elif damage=='duplicate_source':
        duplicate=deepcopy(rows[0]);duplicate['registration']['id']='other';rows.append(duplicate)
    elif damage=='wrong_employee':
        rows[0]['registration']['employee_id']=12;rows[0]['events'][1]['basis']['employee_id']=12
    elif damage=='corrupt':rows[0]['balance']['payroll_refunded']='1.00'
    elif damage=='missing':rows=[{}]
    elif damage=='future_event':rows=[apply(rows[0],event('refund','payroll_refund','1','2027-02','工资2027-02'))]
    else:rows=None
    with pytest.raises(AnnualPaymentError):review.payroll_returns('2027-01',11,rows)
