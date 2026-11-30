"""多月超发须逐笔对应原月份，防止把较晚多发款全部提前扣回。"""
from copy import deepcopy
import pytest
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_recovery_sources import candidates
from app.services.annual_recovery_core import register, append_event, revision
from app.services.annual_recovery_allocation import allocate


def wages():
    return [dict(source_id='nov', period='2026-11', amount='400.00'),
            dict(source_id='sep', period='2026-09', amount='600.00'),
            dict(source_id='oct', period='2026-10', amount='500.00')]


def source_candidates(rows=None, paid='1500.00', earned='800.00'):
    return candidates(11, 2026, earned, paid, 'a'*64, wages() if rows is None else rows)


def register_source(value, due):
    return register(value, expected_source_revision='a'*64, receivable_amount=due,
        locked_through='2026-11', effective_period='2026-12', request_key='claim:'+value['source_id'],
        reason='年度多发核对', verification_basis='原税款和缴费分别核对，逐月确认实际需收回金额')


def test_rechecked_earned_amount_consumes_earliest_original_payments_then_splits_excess():
    original = wages(); before = deepcopy(original); result = source_candidates(original)
    assert [(r['source_id'], r['original_period'], r['source_overpayment']) for r in result] == [('oct', '2026-10', '300.00'), ('nov', '2026-11', '400.00')]
    assert all(r['annual_paid']=='1500.00' and r['gross_overpayment']=='700.00' for r in result)
    assert original == before


def test_hr_actual_amount_is_capped_by_each_original_month_not_the_whole_year():
    first, _ = source_candidates()
    with pytest.raises(AnnualPaymentError): register_source(first, '301')
    assert register_source(first, '250')['balance']['remaining'] == '250.00'


def test_multi_month_actual_receivable_mixed_debts_and_future_wage_adoption_preserve_months():
    first, second = source_candidates(); books = [register_source(first, '250'), register_source(second, '350')]
    ordinary = dict(source_id='oct-si', period='2026-10', amount='100.00', category='social_insurance', label='原个人社保垫付款', order=0, tax_treatment='contribution_month', tax_source_token='b'*64)
    one = allocate('2026-12', 11, '300', [ordinary], [], books)
    assert one['ordinary']['applied_total']=='100.00'
    assert [(r['registration_id'],r['applied']) for r in one['annual_recoveries']] == [('claim:oct','200.00'),('claim:nov','0.00')]
    next_books=[]
    for state, row in zip(books, one['annual_recoveries']):
        e=dict(id='dec:'+row['registration_id'], action='payroll_repayment', amount=row['applied'], period='2026-12', reason='合成工资采用', reference='工资2026-12')
        next_books.append(append_event(state,e,expected_revision=row['expected_revision'],current_source_revision='a'*64))
    second = allocate('2027-01',11,'100',[],[],next_books)
    assert [(r['applied'],r['remaining_after']) for r in second['annual_recoveries']] == [('50.00','0.00'),('50.00','300.00')]
    assert next_books[0]['balance']['payroll_collected']=='200.00'
    assert next_books[1]['balance']['payroll_collected']=='0.00'


@pytest.mark.parametrize('earned', ['1500.00','1600.00'])
def test_no_overpayment_has_no_candidate_but_original_sources_still_checked(earned):
    assert source_candidates(earned=earned)==[]
    with pytest.raises(AnnualPaymentError): source_candidates([], earned=earned)


def test_zero_paid_complete_empty_list_is_not_an_invented_receivable():
    assert source_candidates([], paid='0', earned='0')==[]


@pytest.mark.parametrize('damage', ['missing','duplicate_source','duplicate_period','wrong_year','wrong_amount','float','extra','not_list'])
def test_incomplete_or_duplicate_original_wages_pause_instead_of_guessing(damage):
    rows=wages()
    if damage=='missing':rows.pop()
    elif damage=='duplicate_source':rows[0]['source_id']=rows[1]['source_id']
    elif damage=='duplicate_period':rows[0]['period']=rows[1]['period']
    elif damage=='wrong_year':rows[0]['period']='2025-11'
    elif damage=='wrong_amount':rows[0]['amount']='401'
    elif damage=='float':rows[0]['amount']=400.0
    elif damage=='extra':rows[0]['manual_month']='2026-01'
    elif damage=='not_list':rows=None
    saved=deepcopy(rows)
    with pytest.raises(AnnualPaymentError):candidates(11,2026,'800','1500','a'*64,rows)
    assert rows==saved


def test_recheck_can_read_origin_with_zero_excess_without_creating_initial_claim():
    rows=[dict(source_id='original',period='2026-11',amount='200.00')]
    assert candidates(11,2026,'250','200','a'*64,rows)==[]
    values=candidates(11,2026,'250','200','a'*64,rows,include_zero=True)
    assert len(values)==1 and values[0]['source_id']=='original'
    assert values[0]['gross_overpayment']==values[0]['source_overpayment']=='0.00'
