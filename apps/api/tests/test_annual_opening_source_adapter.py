"""系统内来源适配：实际工资重读、明确确认和可信外部bundle衔接，不保存来源。"""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask
from app.services.annual_opening_source_adapter import (
    normalize_native_opening_sources, normalize_prepared_opening_sources, prepare_native_opening_sources,
)
from app.services.annual_opening_source_review import OpeningSourceReviewError
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_annual_payroll_api import annual_api, plan, trial, lock  # noqa: F401
from tests.test_annual_opening_native_sources import native_wages, normal_lock, read, sources  # noqa: F401

ROOT = '/api/v1/payroll'


def opening(paid='0'):
    return dict(through_period='2026-11', paid_annual=paid, pending_deductions=[dict(
        source_id='unchanged-old-carry', period='2025-12', category='social_insurance', amount='20.00',
        label='原个人缴费待扣', order=0, tax_treatment='contribution_month', tax_source_token='f' * 64)])


def confirmation(wage, **changes):
    result = dict(detail_id=wage['detail_id'], expected_snapshot_digest=wage['native_snapshot_digest'],
        item_ids=list(wage['annual_item_candidate_ids']), no_annual_income=not wage['annual_item_candidate_ids'],
        reason='逐项核对实际原工资，未发现年度款时明确确认', reference='隔离HR原工资核对凭据')
    result.update(changes)
    return result


async def prepare(s, *, value=None, anchor=None, confirmations=None, actor_id=None):
    value = value or await read(s)
    anchor = anchor or opening()
    confirmations = [confirmation(row) for row in value['wages'] if row['can_select_for_opening']] if confirmations is None else confirmations
    async with s.factory() as db:
        return await prepare_native_opening_sources(db, employee_id=s.eid, year=2026, opening=anchor,
            actor_id=s.aid if actor_id is None else actor_id, expected_revision=value['revision'], confirmations=confirmations)


@pytest_asyncio.fixture
async def legacy_annual(native_wages, request):
    s = native_wages
    amount = getattr(request, 'param', '100')
    response = await s.a.post(ROOT + '/schemes', json=dict(code='ADAPTER-' + uuid4().hex[:10],
        name='逐月来源实际发放项目准备', effective_from='2026-01-01'))
    assert response.status_code == 201
    scheme_id = response.json()['id']; s.schemes.append(scheme_id)
    for code, name, formula, kind in [('BASE', '常规工资', 'base_salary', 'income'),
        ('ANN1', '旧收入第一项', amount, 'income'), ('ANN2', '旧收入第二项', amount, 'income'),
        ('SIHF', '个人缴费', 'si_employee + hf_employee', 'deduction')]:
        response = await s.a.post(f'{ROOT}/schemes/{scheme_id}/items', json=dict(
            code=code, name=name, formula=formula, item_type=kind))
        assert response.status_code == 201
    assert (await s.a.post(f'{ROOT}/schemes/{scheme_id}/publish', json={})).status_code == 200
    response = await s.a.post(ROOT + '/calculate', json=dict(period='2026-11', scheme_id=scheme_id, employee_ids=[s.eid]))
    assert response.status_code == 200
    task_id = response.json()['task_id']
    assert (await s.a.post(f'{ROOT}/tasks/{task_id}/lock', json={})).status_code == 200
    async with s.factory() as db:
        task = await db.get(PayrollTask, task_id)
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task_id))
        items = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id))).all()
        snapshot = json.loads(task.rule_snapshot)
        # 明确的旧格式诊断准备：真实工资由正常API生成；只表示旧版原公式与年度采用缺席的格式，
        # 不声称当前API允许跳过年度采用，也不把手工写入当成公司原资料证明。
        for item in items:
            if item.item_code in ('ANN1', 'ANN2'):
                item.formula_used = 'annual_payment'
                next(row for row in snapshot['items'] if row['code'] == item.item_code)['formula'] = item.formula_used
        task.rule_snapshot = json.dumps(snapshot)
        await db.commit()
    yield s


@pytest.mark.asyncio
async def test_explicit_no_annual_uses_actual_original_tax_month_and_actor_and_keeps_old_carry(native_wages):
    s = native_wages
    await normal_lock(s)
    before = await sources(s)
    value = await read(s); original = value['wages'][0]
    body = [confirmation(original)]; anchor = opening(); supplied = deepcopy((body, anchor))
    prepared = await prepare(s, value=value, anchor=anchor, confirmations=body)
    result = normalize_prepared_opening_sources(prepared_native=prepared)
    normalized = result['normalized']
    assert normalized['status'] == 'CHECKED' and normalized['paid_annual'] == '0.00'
    assert normalized['months'][0]['period'] == '2026-11' and normalized['months'][0]['amount'] == '0.00'
    wage, = normalized['wages']
    assert wage['no_annual_income'] and wage['items'] == []
    for key in ('income_tax', 'si_employee', 'hf_employee'):
        assert Decimal(wage['original_tax'][key]) == Decimal(original['original_tax'][key])
    assert {key: wage['original_tax'][key] for key in ('reference', 'digest')} == {
        key: original['original_tax'][key] for key in ('reference', 'digest')}
    assert wage['original_wage_digest'] == original['original_wage_digest']
    assert wage['channels'][0]['hr_review']['reviewed_by'] == s.aid
    assert wage['channels'][0]['detail_id'] == original['detail_id']
    assert normalized['opening_anchor']['pending_deductions'] == anchor['pending_deductions']
    assert not result['confirmation_saved'] and result['native_snapshots'][0]['snapshot'] == original['snapshot']
    assert (body, anchor) == supplied and await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_annual', ['100', '0'], indirect=True)
async def test_all_distinct_annual_projects_including_zero_are_confirmed_by_actual_ids(legacy_annual):
    s = legacy_annual
    value = await read(s); wage, = value['wages']
    assert len(wage['annual_item_candidate_ids']) == 2
    amount = wage['candidate_annual_amount']
    before = await sources(s)
    prepared = await prepare(s, value=value, anchor=opening(amount))
    normalized = normalize_prepared_opening_sources(prepared_native=prepared)['normalized']
    assert normalized['paid_annual'] == amount and len(normalized['wages'][0]['items']) == 2
    assert not normalized['wages'][0]['no_annual_income']
    missing = confirmation(wage); missing['item_ids'] = missing['item_ids'][:1]
    with pytest.raises(OpeningSourceReviewError, match='完整选择'):
        await prepare(s, value=value, anchor=opening(amount), confirmations=[missing])
    denied_zero = confirmation(wage); denied_zero.update(item_ids=[], no_annual_income=True)
    with pytest.raises(OpeningSourceReviewError, match='不能直接确认为无年度款'):
        await prepare(s, value=value, anchor=opening(amount), confirmations=[denied_zero])
    duplicate = confirmation(wage); duplicate['item_ids'] = [duplicate['item_ids'][0]] * 2
    with pytest.raises(OpeningSourceReviewError, match='项目重复'):
        await prepare(s, value=value, anchor=opening(amount), confirmations=[duplicate])
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_table_values_cannot_be_overridden_or_nonannual_items_picked_from_frontend(native_wages):
    s = native_wages
    await normal_lock(s)
    value = await read(s); wage = value['wages'][0]
    before = await sources(s)
    for field, supplied in [('amount', '1'), ('period', '2026-10'), ('original_tax', {}), ('reviewed_by', s.uid)]:
        forged = confirmation(wage); forged[field] = supplied
        with pytest.raises(OpeningSourceReviewError, match='不能提交金额、月份或办理人身份'):
            await prepare(s, value=value, confirmations=[forged])
    for original_item in wage['items']:
        forged = confirmation(wage); forged.update(item_ids=[original_item['id']], no_annual_income=False)
        with pytest.raises(OpeningSourceReviewError, match='完整选择'):
            await prepare(s, value=value, anchor=opening('100000'), confirmations=[forged])
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_confirmation_requires_complete_nonduplicate_actual_wage_list_and_active_actor(native_wages):
    s = native_wages
    await normal_lock(s)
    value = await read(s); one = confirmation(value['wages'][0])
    before = await sources(s)
    for body, message in [([], '尚未逐份确认'), ([one, deepcopy(one)], '重复确认')]:
        with pytest.raises(OpeningSourceReviewError, match=message):
            await prepare(s, value=value, confirmations=body)
    for actor in [True, -1, 2147483647]:
        with pytest.raises(OpeningSourceReviewError, match='操作账号'):
            await prepare(s, value=value, actor_id=actor)
    for key in ('reason', 'reference'):
        for empty in ('', '***'):
            broken = deepcopy(one); broken[key] = empty
            with pytest.raises(OpeningSourceReviewError, match='补齐'):
                await prepare(s, value=value, confirmations=[broken])
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_original_adjustment_or_inventory_change_rejects_old_digest_without_any_source_write(native_wages):
    s = native_wages
    await normal_lock(s)
    old = await read(s); old_confirmation = confirmation(old['wages'][0])
    detail_id = old['wages'][0]['detail_id']
    response = await s.a.post(f'{ROOT}/details/{detail_id}/adjustments', json=dict(
        adjust_type='supplement', amount='5', reason='资料变化使旧来源表单失效'))
    assert response.status_code == 201
    before = await sources(s)
    with pytest.raises(OpeningSourceReviewError, match='清单或资料已经变化'):
        await prepare(s, value=old, confirmations=[old_confirmation])
    fresh = await read(s)
    with pytest.raises(OpeningSourceReviewError, match='这份原工资已变化'):
        await prepare(s, value=fresh, confirmations=[old_confirmation])
    await prepare(s, value=fresh)
    assert await sources(s) == before
    assert (await s.retrial(1)).status_code == 200
    await normal_lock(s, 1)
    before = await sources(s)
    with pytest.raises(OpeningSourceReviewError, match='清单或资料已经变化'):
        await prepare(s, value=fresh)
    two = await read(s)
    with pytest.raises(OpeningSourceReviewError, match='尚未逐份确认'):
        await prepare(s, value=two, confirmations=[confirmation(two['wages'][0])])
    normalized = normalize_prepared_opening_sources(prepared_native=await prepare(s, value=two))['normalized']
    assert normalized['expected_wage_count'] == 2 and normalized['paid_annual'] == '0.00'
    assert await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('damage', ['mixed_formula', 'missing_tax'])
async def test_unresolved_original_data_cannot_be_fixed_by_frontend_confirming_zero(native_wages, damage):
    s = native_wages
    await normal_lock(s)
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
        if damage == 'missing_tax':
            detail.tax_snapshot = None
        else:
            task = await db.get(PayrollTask, s.tids[0])
            item = await db.scalar(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id,
                PayrollDetailItem.item_type == 'income'))
            item.formula_used = 'base_salary + annual_payment'
            snapshot = json.loads(task.rule_snapshot)
            next(row for row in snapshot['items'] if row['code'] == item.item_code)['formula'] = item.formula_used
            task.rule_snapshot = json.dumps(snapshot)
        await db.commit()
    before = await sources(s)
    value = await read(s)
    forged = confirmation(value['wages'][0]); forged.update(item_ids=[], no_annual_income=True)
    with pytest.raises(OpeningSourceReviewError, match='补|核对'):
        await prepare(s, value=value, confirmations=[forged])
    assert await sources(s) == before


def historical_alias(prepared, *, native_item=False, batch='checked-file-1'):
    """仅表示受信外部适配器的规范输出契约，不冒充实际外部导入已完成。"""
    header = deepcopy(prepared['expected_wages'][0])
    items = []
    if native_item:
        original = prepared['system_wages'][0]['items'][0]
        items = [dict(item_key=original['item_key'], mapping_reference='已核对为同一原项目的显式映射',
            item_type='income', purpose='annual_concentrated', basis='pre_tax', amount=original['amount'], original_item_id='file-line-1')]
        header['annual_item_keys'] = [original['item_key']]
    row = {key: deepcopy(value) for key, value in header.items() if key != 'annual_item_keys'}
    row.update(mapping_reference='外部原工资与实际本系统工资的明确对应',
        original_record=dict(system='archive-export', employee_key='mapped-employee', wage_key='original-invoice'),
        document_digest=hashlib.sha256(b'isolated-original-file').hexdigest(), locator='隔离原件/第1行', import_batch=batch,
        no_annual_income=not items, items=items, hr_review=deepcopy(prepared['system_wages'][0]['hr_review']))
    return dict(expected_wages=[header], historical_wages=[row])


@pytest.mark.asyncio
async def test_native_and_verified_external_alias_keep_one_zero_wage_and_stable_origin(native_wages):
    s = native_wages
    await normal_lock(s)
    before = await sources(s)
    prepared = await prepare(s)
    external = historical_alias(prepared)
    one = normalize_prepared_opening_sources(prepared_native=prepared, verified_historical_sources=external)
    again = historical_alias(prepared, batch='checked-file-2')
    two = normalize_prepared_opening_sources(prepared_native=prepared, verified_historical_sources=again)
    assert one['normalized']['expected_wage_count'] == 1 and one['normalized']['paid_annual'] == '0.00'
    assert len(one['normalized']['wages'][0]['channels']) == 2
    assert one['normalized']['months'] == two['normalized']['months']
    assert one['normalized']['revision'] != two['normalized']['revision']
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_verified_external_alias_cannot_count_same_native_item_again(legacy_annual):
    s = legacy_annual
    value = await read(s)
    before = await sources(s)
    prepared = await prepare(s, value=value, anchor=opening(value['wages'][0]['candidate_annual_amount']))
    external = historical_alias(prepared, native_item=True)
    with pytest.raises(OpeningSourceReviewError, match='重复'):
        normalize_prepared_opening_sources(prepared_native=prepared, verified_historical_sources=external)
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_separate_verified_external_wage_merges_without_defaulting_or_rewriting_native_income(native_wages):
    s = native_wages
    await normal_lock(s)
    before = await sources(s)
    prepared = await prepare(s, anchor=opening('100'))
    external = historical_alias(prepared)
    row = external['historical_wages'][0]
    row.update(period='2026-10', original_identity=dict(system='archive-payroll', employee_key='original-E1', wage_key='original-202610'),
        original_record=dict(system='archive-payroll', employee_key='original-E1', wage_key='original-202610'),
        original_wage_digest=hashlib.sha256(b'original-external-wage').hexdigest(), no_annual_income=False,
        items=[dict(item_key='original-year-income-1', mapping_reference='受信外部原项目映射', item_type='income',
            purpose='annual_concentrated', basis='pre_tax', amount='100.00', original_item_id='original-line-1')])
    row['original_tax'] = dict(income_tax='0.00', si_employee='0.00', hf_employee='0.00',
        reference='外部原税费核对凭据', digest=hashlib.sha256(b'original-tax').hexdigest())
    external['expected_wages'] = [{key: deepcopy(value) for key, value in row.items() if key in prepared['expected_wages'][0] and key != 'annual_item_keys'}
        | {'annual_item_keys': ['original-year-income-1']}]
    supplied = deepcopy(external)
    value = normalize_prepared_opening_sources(prepared_native=prepared, verified_historical_sources=external)['normalized']
    assert [(month['period'], month['amount']) for month in value['months']] == [('2026-10', '100.00'), ('2026-11', '0.00')]
    assert value['paid_annual'] == '100.00' and value['expected_wage_count'] == 2
    native = next(wage for wage in value['wages'] if wage['period'] == '2026-11')
    assert native['no_annual_income'] and native['amount'] == '0.00'
    assert external == supplied and await sources(s) == before


@pytest.mark.asyncio
async def test_missing_or_conflicting_external_mapping_cannot_invent_another_native_identity(native_wages):
    s = native_wages
    await normal_lock(s)
    before = await sources(s)
    prepared = await prepare(s)
    for damage in ('missing_reference', 'conflicting_tax', 'foreign_native', 'raw_native_relabelled'):
        external = historical_alias(prepared)
        row = external['historical_wages'][0]
        if damage == 'missing_reference': row['mapping_reference'] = ''
        if damage == 'conflicting_tax': row['original_tax']['income_tax'] = '1.00'
        if damage == 'foreign_native': row['original_identity']['wage_key'] = 'payroll-detail:2147483647'
        if damage == 'raw_native_relabelled':
            row['original_record'] = deepcopy(row['original_identity'])
            row['original_identity']['system'] = 'renamed-external-system'
        with pytest.raises(OpeningSourceReviewError):
            normalize_prepared_opening_sources(prepared_native=prepared, verified_historical_sources=external)
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_actual_annual_adoption_is_excluded_and_cannot_return_through_external_mapping(annual_api):
    s = annual_api
    await plan(s, [dict(month=11, ratio='1')])
    response = await trial(s); assert response.status_code == 200
    assert (await lock(s, response.json()['task_id'])).status_code == 200
    value = await read(s); wage, = value['wages']
    before = await sources(s)
    prepared = await prepare(s, value=value)
    result = normalize_prepared_opening_sources(prepared_native=prepared)
    assert result['normalized']['wages'] == [] and result['normalized']['paid_annual'] == '0.00'
    assert result['adopted_exclusions'][0]['annual_record_ids']
    external = dict(expected_wages=[], historical_wages=[dict(original_identity=deepcopy(wage['original_identity']),
        original_record=deepcopy(wage['original_identity']))])
    with pytest.raises(OpeningSourceReviewError, match='已采用或不在本次'):
        normalize_prepared_opening_sources(prepared_native=prepared, verified_historical_sources=external)
    with pytest.raises(OpeningSourceReviewError, match='不属于本次未采用'):
        await prepare(s, value=value, confirmations=[confirmation(wage)])
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_final_total_is_checked_without_balancing_rows_and_convenience_entry_is_readonly(native_wages):
    s = native_wages
    await normal_lock(s)
    value = await read(s)
    before = await sources(s)
    prepared = await prepare(s, value=value, anchor=opening('1'))
    with pytest.raises(OpeningSourceReviewError, match='合计不一致'):
        normalize_prepared_opening_sources(prepared_native=prepared)
    async with s.factory() as db:
        result = await normalize_native_opening_sources(db, employee_id=s.eid, year=2026, opening=opening(),
            actor_id=s.aid, expected_revision=value['revision'], confirmations=[confirmation(value['wages'][0])])
        assert not db.new and not db.dirty and not db.deleted
    assert result['normalized']['paid_annual'] == '0.00' and not result['confirmation_saved']
    assert await sources(s) == before
