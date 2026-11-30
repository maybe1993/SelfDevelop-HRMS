"""按已确认的收回口径核对余额；纯计算不替代真实接口、权限及工资检查。"""
from copy import deepcopy
from decimal import Decimal as D
import pytest
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_recovery_core import candidate, register, replay, revision, append_event, money
from app.services.annual_recovery_allocation import allocate


def book(key='claim1', original='2026-11', amount='700.00', employee=11):
    value = candidate(employee, 2026, '1000', '2000', 'a'*64, source_id='wage:'+key, source_overpayment='1000.00', original_period=original)
    return register(value, expected_source_revision='a'*64, receivable_amount=amount,
        locked_through='2026-11', effective_period='2026-12',
        request_key=key, reason='合成年度多发款核对', verification_basis='税款和个人缴费分别核对后，需收回此金额')


def event(key='first', action='receipt', value='100', period='2026-12', reference='合成归还凭据1'):
    return dict(id=key, action=action, amount=value, period=period, reason='合成收回核对', reference=reference)


def apply(state, value):
    return append_event(state, value, expected_revision=revision(state), current_source_revision='a'*64)


def component(key, period, value='100.00', order=0):
    return dict(source_id=key, period=period, category='social_insurance', amount=value,
        label='原个人社保垫付款', order=order, tax_treatment='contribution_month', tax_source_token='b'*64)


def test_gross_difference_and_hr_receivable_remain_separate():
    state = book()
    assert state['registration']['gross_overpayment'] == '1000.00'
    assert state['registration']['receivable_amount'] == state['balance']['remaining'] == '700.00'
    assert state['registration']['original_period'] == '2026-11'
    assert state['events'] == []


def test_partial_cash_cross_year_payroll_and_settlement_preserve_history():
    initial = book(); saved = deepcopy(initial)
    cash = apply(initial, event())
    assert initial == saved and cash['balance']['remaining'] == '600.00'
    wage = apply(cash, event('jan', 'payroll_repayment', '250', '2027-01', '工资2027-01'))
    done = apply(wage, event('feb', 'payroll_repayment', '350', '2027-02', '工资2027-02'))
    assert done['status'] == 'settled' and len(done['events']) == 3
    assert done['balance'] == dict(remaining='0.00', received='100.00', payroll_collected='600.00', cancelled='0.00')
    assert done['registration'] == initial['registration']
    assert replay(done['registration'], done['events']) == done
    with pytest.raises(AnnualPaymentError): apply(done, event('over', value='0.01', period='2027-02', reference='其他凭据'))


def test_same_request_retry_works_but_changed_body_does_not():
    first = event(); after = apply(book(), first)
    assert append_event(after, first, expected_revision='stale', current_source_revision='c'*64) == after
    with pytest.raises(AnnualPaymentError): apply(after, first | {'amount': '101'})
    with pytest.raises(AnnualPaymentError): apply(after, event('other'))


@pytest.mark.parametrize('damage', ['stale', 'source', 'derived', 'duplicate_history', 'amount_history'])
def test_old_or_changed_records_pause_without_modifying_state(damage):
    state = apply(book(), event()); value = event('second', reference='另一凭据')
    expected = revision(state); source = 'a'*64
    if damage == 'stale': expected = '0'*64
    elif damage == 'source': source = 'c'*64
    elif damage == 'derived': state['balance']['remaining'] = '700.00'
    elif damage == 'duplicate_history': state['events'].append(deepcopy(state['events'][0]))
    elif damage == 'amount_history': state['events'][0]['amount'] = '99.00'
    saved = deepcopy(state)
    with pytest.raises(AnnualPaymentError):
        append_event(state, value, expected_revision=expected, current_source_revision=source)
    assert state == saved


def test_zero_payroll_adoption_is_not_cash_but_prevents_voiding_used_record():
    state = apply(book(), event('zero', 'payroll_repayment', '0', reference='工资2026-12'))
    assert state['balance']['remaining'] == '700.00' and state['used_by_wages'] == ['工资2026-12']
    with pytest.raises(AnnualPaymentError): apply(state, event('void', 'cancel', '0', reference=''))
    with pytest.raises(AnnualPaymentError): apply(state, event('again', 'payroll_repayment', '1', reference='工资2026-12'))


def test_unused_void_is_not_waiver_or_receipt_and_changed_source_can_be_resolved():
    state = book(); value = event('void', 'cancel', '0', reference='')
    voided = append_event(state, value, expected_revision=revision(state), current_source_revision='c'*64)
    assert voided['status'] == 'cancelled'
    assert voided['balance'] == dict(remaining='0.00', received='0.00', payroll_collected='0.00', cancelled='700.00')
    with pytest.raises(AnnualPaymentError): apply(voided, event())
    with pytest.raises(AnnualPaymentError): apply(apply(book(), event()), value)


@pytest.mark.parametrize('value', [True, 1, 1.2, '-1', 'NaN', 'Infinity', '1e2', '1.001', '', '***', D('NaN'), D('Infinity'), D('1.001'), '1000000000000'])
def test_unclear_money_is_refused(value):
    with pytest.raises(AnnualPaymentError): money(value, '金额')


@pytest.mark.parametrize('change', [dict(original_period='2025-11'), dict(original_period='2026-12'),
    dict(effective_period='2026-11'), dict(verification_basis='***'), dict(receivable_amount='1001'), dict(extra=True)])
def test_registration_requires_source_month_unlocked_period_and_explained_actual_amount(change):
    state = book(); value = state['registration'] | change
    with pytest.raises(AnnualPaymentError): replay(value, [])


@pytest.mark.parametrize('change', [dict(amount='701'), dict(period='2026-11'), dict(reference=''),
    dict(action='waive'), dict(action='cancel', amount='0', reference='不可当收款凭据')])
def test_unapproved_or_excessive_event_is_refused(change):
    with pytest.raises(AnnualPaymentError): apply(book(), event() | change)


def test_old_months_first_same_month_original_debts_first_current_debts_after_older_recovery():
    old = [component('nov', '2026-11', '50.00'), component('oct', '2026-10', '20.00')]
    current = [component('dec', '2026-12', '100.00')]; claim = book(amount='90.00')
    before = deepcopy((old, current, claim))
    result = allocate('2026-12', 11, '100.00', old, current, [claim])
    assert [(r['source']['source_id'], r['applied']) for r in result['ordinary']['applied']] == [('oct', '20.00'), ('nov', '50.00'), ('dec', '0.00')]
    assert result['annual_recoveries'][0]['applied'] == '30.00'
    assert result['annual_recoveries'][0]['remaining_after'] == '60.00'
    assert result['remaining_pay'] == '0.00'
    assert (old, current, claim) == before
    assert result['ordinary']['applied'][0]['source']['tax_source_token'] == 'b'*64


def test_cross_year_priority_is_month_before_category_and_no_negative_pay():
    old = [component('nov', '2026-11', '100.00')]
    early = book('earlier', '2026-10', '50.00'); later = book('later', '2026-11', '50.00')
    result = allocate('2027-01', 11, '60.00', old, [], [later, early])
    assert [(r['registration_id'], r['applied']) for r in result['annual_recoveries']] == [('earlier', '50.00'), ('later', '0.00')]
    assert result['ordinary']['applied'][0]['applied'] == '10.00' and result['remaining_pay'] == '0.00'


def test_settled_cancelled_future_claims_not_collected_and_full_amount_leaves_surplus():
    settled = apply(book('settled', amount='100'), event(value='100'))
    cancelled = apply(book('cancelled'), event('void', 'cancel', '0', reference=''))
    future = book('future'); future['registration']['effective_period'] = '2027-02'
    result = allocate('2027-01', 11, '500', [], [], [settled, cancelled, future, book('open', amount='200')])
    assert result['annual_recovery_total'] == '200.00' and result['remaining_pay'] == '300.00'
    assert len(result['annual_recoveries']) == 1


@pytest.mark.parametrize('damage', ['duplicate', 'employee', 'derived', 'missing', 'future_event', 'ordinary_duplicate', 'old_period', 'current_period', 'not_list'])
def test_invalid_combined_sources_cannot_be_treated_as_zero(damage):
    claims = [book()]; old = [component('old', '2026-11')]; current = []
    if damage == 'duplicate': claims.append(deepcopy(claims[0]))
    elif damage == 'employee': claims = [book(employee=12)]
    elif damage == 'derived': claims[0]['balance']['remaining'] = '1.00'
    elif damage == 'missing': claims = [{}]
    elif damage == 'future_event': claims = [apply(book(), event(period='2027-02'))]
    elif damage == 'ordinary_duplicate': old.append(deepcopy(old[0]))
    elif damage == 'old_period': old[0]['period'] = '2027-01'
    elif damage == 'current_period': current = [component('bad', '2026-12')]
    elif damage == 'not_list': claims = None
    saved = deepcopy((claims, old, current))
    with pytest.raises(AnnualPaymentError): allocate('2027-01', 11, '100', old, current, claims)
    assert (claims, old, current) == saved


def test_two_registrations_cannot_duplicate_same_original_wage_even_if_one_settled():
    first = book(); second = book('another')
    second['registration']['source_id'] = first['registration']['source_id']
    for original in [first, apply(book(amount='100'), event(value='100'))]:
        with pytest.raises(AnnualPaymentError):
            allocate('2027-01', 11, '100', [], [], [original, second])
    cancelled = apply(first, event('void', 'cancel', '0', reference=''))
    result = allocate('2027-01', 11, '100', [], [], [cancelled, second])
    assert result['annual_recovery_total'] == '100.00'


def test_explicit_zero_receivable_is_reviewed_not_missing_or_received():
    state = book(amount='0.00')
    assert state['status']=='settled' and state['balance']==dict(remaining='0.00',received='0.00',payroll_collected='0.00',cancelled='0.00')
    assert state['registration']['gross_overpayment']=='1000.00' and state['events']==[]
    result=allocate('2026-12',11,'100',[],[],[state])
    assert result['annual_recovery_total']=='0.00' and result['annual_recoveries'][0]['applied']=='0.00'
    used=apply(state,event('wage-zero','payroll_repayment','0',reference='工资2026-12'))
    assert used['used_by_wages']==['工资2026-12']
    with pytest.raises(AnnualPaymentError):apply(used,event('void','cancel','0',reference=''))
    assert apply(state,event('void','cancel','0',reference=''))['status']=='cancelled'
    with pytest.raises(AnnualPaymentError):book(amount='')
    with pytest.raises(AnnualPaymentError):apply(state,event(value='0'))
