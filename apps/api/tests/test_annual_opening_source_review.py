"""旧期初来源纯规则；不使用数据库、网络或认证替代，不代表实际来源已经核验。"""
from copy import deepcopy
import hashlib

import pytest

from app.services.annual_opening_source_review import OpeningSourceReviewError, normalize_opening_sources


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def opening(paid='150.00', through='2026-11'):
    return dict(through_period=through, paid_annual=paid, pending_deductions=[dict(
        source_id='existing-old-debt', period='2025-12', category='social_insurance', amount='20.00',
        label='原个人社保垫付', order=0, tax_treatment='contribution_month', tax_source_token='f' * 64)])


def wage(wage_key='W1', period='2026-09', keys=('A', 'B')):
    return dict(employee_id=11, period=period,
        original_identity=dict(system='original-payroll', employee_key='E11', wage_key=wage_key),
        original_wage_digest=digest('original-wage-' + wage_key), annual_item_keys=list(keys),
        original_tax=dict(income_tax='5.00', si_employee='10.00', hf_employee='8.00',
                          reference='原税费核对记录-' + wage_key, digest=digest('original-tax-' + wage_key)))


def reviewed():
    return dict(reviewed_by=7, confirmed=True, reference='HR原资料核对记录', reason='已分别核对原年度收入和税费')


def row(w, items, kind='system', detail=42, batch='batch-1'):
    value = {key: deepcopy(value) for key, value in w.items() if key != 'annual_item_keys'}
    value.update(mapping_reference='原工资身份映射依据', hr_review=reviewed(),
        no_annual_income=not items, items=[dict(item_key=key, mapping_reference='原收入项目映射依据',
            item_type='income', purpose='annual_concentrated', basis='pre_tax', amount=amount,
            **({'item_id': source} if kind == 'system' else {'original_item_id': source}))
            for key, amount, source in items])
    if kind == 'system':
        value.update(task_id=detail + 100, detail_id=detail, task_status='locked', detail_status='locked',
                     native_snapshot_digest=digest('native-' + str(detail)))
    else:
        value.update(original_record=deepcopy(w['original_identity']), document_digest=digest('document'),
                     locator='原工资表/第20行', import_batch=batch)
    return value


def run(expected, system=None, historical=None, paid='150.00', anchor=None):
    return normalize_opening_sources(11, 2026, anchor or opening(paid), expected,
                                    [] if system is None else system, [] if historical is None else historical)


def test_same_wage_multiple_income_items_and_split_rows_merge_without_changing_inputs():
    w = wage()
    first = row(w, [('A', '100.00', 101)])
    second = row(w, [('B', '50.00', 102)])
    inputs = (opening(), [w], [first, second], [])
    before = deepcopy(inputs)
    result = normalize_opening_sources(11, 2026, *inputs)
    assert result['paid_annual'] == '150.00' and len(result['wages']) == len(result['months']) == 1
    assert [item['item_key'] for item in result['wages'][0]['items']] == ['A', 'B']
    assert result['months'][0]['source_id'] == 'legacy-opening:11:2026-09'
    assert result['opening_anchor']['pending_deductions'] == before[0]['pending_deductions']
    assert result == run([w], [second, first])
    assert inputs == before
    result['opening_anchor']['pending_deductions'][0]['amount'] = '999.00'
    assert inputs == before


def test_different_wages_in_same_month_and_another_month_are_preserved():
    a = wage(keys=('A',)); b = wage('W2', keys=('B',)); c = wage('W3', '2026-11', ('C',))
    result = run([c, a, b], [row(b, [('B', '50', 102)], detail=43), row(a, [('A', '100', 101)])],
                 [row(c, [('C', '25', 'c-original')], kind='historical')], paid='175')
    assert [(month['period'], month['amount']) for month in result['months']] == [('2026-09', '150.00'), ('2026-11', '25.00')]
    assert len(result['months'][0]['wage_ids']) == 2 and len(result['wages']) == 3


def test_explicit_cross_type_identity_mapping_merges_distinct_original_items():
    w = wage()
    native = row(w, [('A', '100', 101)])
    imported = row(w, [('B', '50', 'legacy-income-2')], kind='historical')
    imported['original_record']['system'] = 'other-original-system'
    imported['mapping_reference'] = '原系统工资单与本系统明细的明确对应记录'
    result = run([w], [native], [imported])
    assert len(result['wages']) == 1 and result['months'][0]['amount'] == '150.00'
    assert {channel['kind'] for channel in result['wages'][0]['channels']} == {'system_wage', 'historical_import'}
    assert {item['channel_id'] for item in result['wages'][0]['items']} == {
        channel['channel_id'] for channel in result['wages'][0]['channels']}


@pytest.mark.parametrize('cross_type', [False, True])
def test_same_original_item_cannot_be_recounted_by_new_batch_or_type(cross_type):
    w = wage(keys=('A',))
    imported = row(w, [('A', '100', 'old-a')], kind='historical', batch='later-batch')
    first = row(w, [('A', '100', 101)]) if cross_type else row(w, [('A', '100', 'old-a')], kind='historical')
    with pytest.raises(OpeningSourceReviewError, match='重复'):
        run([w], [first] if cross_type else [], [imported] if cross_type else [first, imported], paid='200')


def test_zero_annual_total_retains_explicit_no_annual_month_and_zero_income_item():
    none = wage(keys=()); zero = wage('W2', '2026-10', ('Z',))
    result = run([none, zero], [row(none, [])], [row(zero, [('Z', '0', 'zero-line')], kind='historical')], paid='0')
    assert [(month['period'], month['amount']) for month in result['months']] == [('2026-09', '0.00'), ('2026-10', '0.00')]
    assert [value['no_annual_income'] for value in result['wages']] == [True, False]
    assert result['paid_annual'] == '0.00'


def test_zero_with_explicit_empty_inventory_does_not_invent_any_month():
    result = run([], paid='0', anchor=opening('0', through='2025-12'))
    assert result['months'] == result['wages'] == []
    assert result['opening_anchor']['pending_deductions'][0]['period'] == '2025-12'


@pytest.mark.parametrize('missing', ['wage', 'item'])
def test_even_equal_total_cannot_hide_missing_zero_wage_or_income_item(missing):
    w = wage(keys=('A', 'ZERO')) if missing == 'item' else wage(keys=('A',))
    expected = [w] if missing == 'item' else [w, wage('W2', keys=())]
    with pytest.raises(OpeningSourceReviewError, match='省略'):
        run(expected, [row(w, [('A', '100', 101)])], paid='100')


def test_duplicate_inventory_alias_with_identical_header_does_not_add_a_wage():
    w = wage(keys=('A',))
    result = run([w, deepcopy(w)], [row(w, [('A', '100', 101)])], paid='100')
    assert result['expected_wage_count'] == 1 and len(result['wages']) == 1


@pytest.mark.parametrize('conflict', ['employee', 'period', 'wage_digest', 'tax'])
def test_conflicting_wage_header_cannot_merge_even_if_money_matches(conflict):
    w = wage(keys=('A',)); supplied = row(w, [('A', '100', 101)])
    if conflict == 'employee': supplied['employee_id'] = 12
    if conflict == 'period': supplied['period'] = '2026-10'
    if conflict == 'wage_digest': supplied['original_wage_digest'] = 'a' * 64
    if conflict == 'tax': supplied['original_tax']['income_tax'] = '6'
    with pytest.raises(OpeningSourceReviewError): run([w], [supplied], paid='100')


@pytest.mark.parametrize('status_field', ['task_status', 'detail_status'])
def test_native_wage_must_be_locked(status_field):
    w = wage(keys=('A',)); supplied = row(w, [('A', '100', 101)])
    supplied[status_field] = 'draft'
    with pytest.raises(OpeningSourceReviewError, match='锁定'): run([w], [supplied], paid='100')


def test_adjusted_native_wage_remains_original_income_and_tax_without_net_adjustment():
    w = wage(keys=('A',)); supplied = row(w, [('A', '100', 101)])
    supplied['detail_status'] = 'adjusted'
    result = run([w], [supplied], paid='100')
    assert result['wages'][0]['amount'] == '100.00'
    assert result['wages'][0]['original_tax'] == w['original_tax']


@pytest.mark.parametrize('field,value', [('task_status', 'locked'), ('detail_id', 42), ('kind', 'system_wage')])
def test_historical_record_cannot_label_itself_as_native_locked(field, value):
    w = wage(keys=('A',)); supplied = row(w, [('A', '100', 'old-a')], kind='historical')
    supplied[field] = value
    with pytest.raises(OpeningSourceReviewError, match='未读完整'): run([w], [], [supplied], paid='100')


@pytest.mark.parametrize('missing', ['wage_mapping', 'item_mapping', 'tax_reference', 'tax_digest', 'document', 'locator', 'hr'])
def test_missing_source_mapping_or_tax_and_review_evidence_stays_pending(missing):
    w = wage(keys=('A',)); supplied = row(w, [('A', '100', 'old-a')], kind='historical')
    if missing == 'wage_mapping': supplied['mapping_reference'] = ''
    if missing == 'item_mapping': supplied['items'][0]['mapping_reference'] = ''
    if missing == 'tax_reference': supplied['original_tax']['reference'] = ''
    if missing == 'tax_digest': supplied['original_tax']['digest'] = ''
    if missing == 'document': supplied['document_digest'] = ''
    if missing == 'locator': supplied['locator'] = ''
    if missing == 'hr': supplied['hr_review']['confirmed'] = False
    with pytest.raises(OpeningSourceReviewError): run([w], [], [supplied], paid='100')


@pytest.mark.parametrize('field,value', [('basis', 'bank_net'), ('purpose', 'mixed_income'), ('item_type', 'deduction')])
def test_net_pay_or_unclassified_mixed_items_cannot_replace_annual_gross(field, value):
    w = wage(keys=('A',)); supplied = row(w, [('A', '100', 101)])
    supplied['items'][0][field] = value
    with pytest.raises(OpeningSourceReviewError, match='税前'): run([w], [supplied], paid='100')


@pytest.mark.parametrize('bad', [True, .1, '1.001', 'NaN', 'Infinity', '-1'])
def test_money_must_be_exact_finite_nonnegative_cents(bad):
    w = wage(keys=('A',)); supplied = row(w, [('A', bad, 101)])
    with pytest.raises(OpeningSourceReviewError): run([w], [supplied], paid='100')


def test_total_mismatch_or_missing_rows_never_creates_balancing_month():
    w = wage(keys=('A',))
    with pytest.raises(OpeningSourceReviewError, match='合计'):
        run([w], [row(w, [('A', '100', 101)])], paid='101')
    with pytest.raises(OpeningSourceReviewError, match='合计'): run([], paid='100')
    with pytest.raises(OpeningSourceReviewError, match='清单'):
        normalize_opening_sources(11, 2026, opening('0'), None, [], [])


def test_new_batch_changes_review_revision_but_not_original_month_identity_or_fiscal_revision():
    w = wage(keys=('A',))
    one = run([w], [], [row(w, [('A', '100', 'old-a')], kind='historical')], paid='100')
    two = run([w], [], [row(w, [('A', '100', 'old-a')], kind='historical', batch='batch-2')], paid='100')
    assert one['months'] == two['months'] and one['paid_annual'] == two['paid_annual']
    assert one['revision'] != two['revision']


def test_same_total_but_changed_income_allocation_changes_month_revision_not_month_id():
    w = wage()
    one = run([w], [row(w, [('A', '100', 101), ('B', '50', 102)])])
    updated = deepcopy(w)
    updated['original_wage_digest'] = digest('原资料补齐后的工资摘要')
    two = run([updated], [row(updated, [('A', '90', 101), ('B', '60', 102)])])
    assert one['months'][0]['source_id'] == two['months'][0]['source_id']
    assert one['months'][0]['source_revision'] != two['months'][0]['source_revision']
    assert one['opening_digest'] == two['opening_digest']


@pytest.mark.parametrize('kind', ['system', 'historical'])
def test_raw_origin_cannot_be_remapped_to_two_canonical_wages(kind):
    a = wage(keys=('A',)); b = wage('W2', keys=('B',))
    first = row(a, [('A', '100', 101 if kind == 'system' else 'line-1')], kind=kind)
    second = row(b, [('B', '50', 102 if kind == 'system' else 'line-2')], kind=kind)
    if kind == 'historical': second['original_record'] = deepcopy(first['original_record'])
    with pytest.raises(OpeningSourceReviewError, match='映射|身份'):
        run([a, b], [first, second] if kind == 'system' else [], [first, second] if kind == 'historical' else [])


@pytest.mark.parametrize('period', ['2025-11', '2026-12', None])
def test_other_year_later_or_missing_period_cannot_be_inferred(period):
    w = wage(period=period, keys=('A',))
    with pytest.raises(OpeningSourceReviewError): run([w], [row(w, [('A', '100', 101)])], paid='100')


@pytest.mark.parametrize('kind', ['system', 'historical'])
def test_same_raw_item_cannot_hide_under_two_different_canonical_item_keys(kind):
    w = wage()
    raw_id = 101 if kind == 'system' else 'original-line-1'
    rows = [row(w, [('A', '100', raw_id)], kind=kind), row(w, [('B', '50', raw_id)], kind=kind)]
    with pytest.raises(OpeningSourceReviewError, match='重复|映射'):
        run([w], rows if kind == 'system' else [], rows if kind == 'historical' else [])


def test_explicit_zero_original_tax_is_kept_and_not_invented_from_missing_values():
    w = wage(keys=('A',))
    for field in ('income_tax', 'si_employee', 'hf_employee'):
        w['original_tax'][field] = '0'
    result = run([w], [row(w, [('A', '100', 101)])], paid='100')
    assert {field: result['wages'][0]['original_tax'][field] for field in ('income_tax', 'si_employee', 'hf_employee')} == {
        'income_tax': '0.00', 'si_employee': '0.00', 'hf_employee': '0.00'}
