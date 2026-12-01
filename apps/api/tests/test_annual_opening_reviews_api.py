"""管理员逐月来源保存/回读的真实Cookie准备；不运行本地测试，不代表工资采用。"""
import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.annual_opening_review import AnnualOpeningReview
from app.models.annual_payment import AnnualPaymentPlan
from app.models.hr import SalaryProfile
from app.models.legacy_payroll import (
    LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion,
)
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_annual_opening_native_sources import native_wages, normal_lock, sources  # noqa: F401
from tests.test_annual_opening_native_api import native_api, reader, append_plan, keys, FULL  # noqa: F401
from tests.test_annual_opening_source_adapter import legacy_annual  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_legacy_payroll_sources import mapping, wage

PERMISSIONS = ['payroll:read', 'salary:write']
SENSITIVE = {'snapshot', 'native_snapshots', 'formula', 'formula_used', 'rule_snapshot', 'variables',
    'tax_snapshot', 'annual_payroll_basis', 'basis', 'salary_profiles', 'pending_deductions',
    'tax_source_token', 'phone', 'birth_date', 'hire_date', 'leave_date', 'original_identity',
    'external_source_references', 'mapping_reference', 'document_digest', 'locator'}


@pytest_asyncio.fixture
async def review_api(native_api):
    s = native_api
    s.review_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/reviews'
    s.lp_prefix = 'ORA-' + uuid4().hex[:12]
    try:
        yield s
    finally:
        async with s.factory() as db:
            people = [s.eid, s.native_api_other]
            for ident in (await db.scalars(select(AnnualOpeningReview.id).where(
                AnnualOpeningReview.employee_id.in_(people)).order_by(AnnualOpeningReview.id.desc()))).all():
                await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.id == ident))
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == s.native_api_other))
            await db.execute(delete(SalaryProfile).where(SalaryProfile.employee_id == s.native_api_other))
            maps = select(LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))
            wages = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(maps))
            await db.execute(delete(LegacyPayrollWageVersion).where(LegacyPayrollWageVersion.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollWage).where(LegacyPayrollWage.id.in_(wages)))
            await db.execute(delete(LegacyPayrollEmployeeVersion).where(LegacyPayrollEmployeeVersion.mapping_id.in_(maps)))
            await db.execute(delete(LegacyPayrollEmployee).where(LegacyPayrollEmployee.id.in_(maps)))
            await db.commit()


async def form(s, client=None):
    client = client or s.a
    response = await client.get(s.review_path, params={'year': 2026})
    assert response.status_code == 200
    value = response.json()
    native = await client.get(s.native_api_path, params={'year': 2026})
    assert native.status_code == 200
    confirmations = [dict(detail_id=row['detail_id'], expected_snapshot_digest=row['native_snapshot_digest'],
        item_ids=row['annual_item_candidate_ids'], no_annual_income=not row['annual_item_candidate_ids'],
        reason='已逐份核对原收入项目，普通工资不当作年度款', reference='合成原工资核对凭据')
        for month in native.json()['months'] for row in month['wages'] if row['can_select_for_opening']]
    return dict(plan_id=value['plan_id'], plan_digest=value['plan_digest'],
        expected_configuration_token=value['configuration_token'], native_read_revision=value['native_read_revision'],
        expected_previous_digest=value['expected_previous_digest'], confirmations=confirmations,
        request_key=uuid4().hex, reason='补齐本系统原工资的逐月来源核对')


async def count(s):
    async with s.factory() as db:
        return len((await db.scalars(select(AnnualOpeningReview).where(AnnualOpeningReview.employee_id == s.eid))).all())


async def writer(s, mode='company'):
    binding = s.native_api_other if mode == 'outside' else s.eid
    assert (await patch_user(s.a, s.uid, {'employee_id': binding})).status_code == 200
    scope = 'self' if mode in ('self', 'outside') else 'company'
    assert (await patch_role(s.a, s.rid, {'data_scope_type': scope})).status_code == 200
    permissions = ['payroll:read'] if mode == 'no_write' else ['salary:write'] if mode == 'no_read' else PERMISSIONS
    policy = {} if mode == 'hidden' else {'payroll:view_amount': {'approval': 'visible'}} if mode == 'wrong_context' else FULL
    result = await role_login(s, permissions, policy)
    assert result.cookies.get('session_id')
    return result


@pytest.mark.asyncio
async def test_actual_native_zero_confirmation_saved_read_and_retried_with_original_records_unchanged(review_api):
    s = review_api; worker = await writer(s, 'self'); body = await form(s, worker)
    before = await sources(s)
    response = await worker.post(s.review_path, params={'year': 2026}, json=body)
    assert response.status_code == 201 and not response.json()['idempotent']
    value = response.json()['review']
    assert value['created_by'] == s.uid and value['months'] == [dict(period='2026-11', amount='0.00', wage_count=1)]
    assert value['opening']['paid_annual'] == '0.00' and not value['payroll_integration']
    assert not keys(response.json()) & SENSITIVE
    repeated = await worker.post(s.review_path, params={'year': 2026}, json=body)
    assert repeated.status_code == 201 and repeated.json()['idempotent'] and repeated.json()['id'] == value['id']
    history = await worker.get(s.review_path, params={'year': 2026})
    assert history.status_code == 200 and history.json()['total'] == 1
    assert history.json()['items'][0]['status'] == 'CURRENT'
    assert history.json()['expected_previous_digest'] == value['digest']
    assert not keys(history.json()) & SENSITIVE
    assert await count(s) == 1 and await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['company', 'self', 'outside', 'no_read', 'only_display', 'hidden', 'wrong_context'])
async def test_history_uses_real_read_role_scope_and_amount_permission(review_api, mode):
    s = review_api
    assert (await s.a.post(s.review_path, params={'year': 2026}, json=await form(s))).status_code == 201
    worker = await reader(s, mode)
    before = await sources(s)
    response = await worker.get(s.review_path, params={'year': 2026})
    if mode in ('company', 'self'):
        assert response.status_code == 200 and response.json()['total'] == 1
        assert not response.json()['can_save'] and response.json()['configuration_token'] is None
        assert not keys(response.json()) & SENSITIVE
    else:
        assert response.status_code == (404 if mode == 'outside' else 403)
        assert not {'items', 'configuration_token', 'native_read_revision', 'plan_digest'} & response.json().keys()
    assert await count(s) == 1 and await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['company', 'self', 'outside', 'no_write', 'no_read', 'hidden', 'wrong_context'])
async def test_save_requires_actual_salary_write_read_amount_and_employee_range(review_api, mode):
    s = review_api; body = await form(s); worker = await writer(s, mode)
    before = await sources(s)
    response = await worker.post(s.review_path, params={'year': 2026}, json=body)
    if mode in ('company', 'self'):
        assert response.status_code == 201 and await count(s) == 1
    else:
        assert response.status_code == (404 if mode == 'outside' else 403) and await count(s) == 0
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_changed_current_plan_rejects_old_form_and_preserves_both_plans(review_api):
    s = review_api; body = await form(s)
    latest = await append_plan(s, ratios=[dict(month=11, ratio='.25'), dict(month=12, ratio='.75')])
    assert latest != body['plan_id']
    before = await sources(s)
    response = await s.a.post(s.review_path, params={'year': 2026}, json=body)
    assert response.status_code == 409 and '重新' in response.json()['message']
    assert await count(s) == 0 and await sources(s) == before


@pytest.mark.asyncio
async def test_changed_actual_source_rejects_old_form_without_changing_original_adjustment(review_api):
    s = review_api; body = await form(s); detail = body['confirmations'][0]['detail_id']
    assert (await s.a.post(f'/api/v1/payroll/details/{detail}/adjustments', json=dict(
        adjust_type='supplement', amount='20', reason='合成原工资在核对表单打开后独立调整'))).status_code == 201
    before = await sources(s)
    response = await s.a.post(s.review_path, params={'year': 2026}, json=body)
    assert response.status_code == 409 and await count(s) == 0 and await sources(s) == before


@pytest.mark.asyncio
async def test_retry_after_original_change_reads_old_review_as_needing_review_without_new_save(review_api):
    s = review_api; body = await form(s)
    first = await s.a.post(s.review_path, params={'year': 2026}, json=body); assert first.status_code == 201
    detail = body['confirmations'][0]['detail_id']
    assert (await s.a.post(f'/api/v1/payroll/details/{detail}/adjustments', json=dict(
        adjust_type='supplement', amount='20', reason='保存核对后的正常原工资调整'))).status_code == 201
    before = await sources(s)
    response = await s.a.post(s.review_path, params={'year': 2026}, json=body)
    assert response.status_code == 201 and response.json()['idempotent'] and response.json()['id'] == first.json()['id']
    assert response.json()['review']['status'] == 'NEEDS_REVIEW'
    assert await count(s) == 1 and await sources(s) == before


@pytest.mark.asyncio
async def test_same_request_changed_content_and_unconfirmed_wage_are_not_saved(review_api):
    s = review_api; body = await form(s)
    omitted = dict(body, confirmations=[])
    assert (await s.a.post(s.review_path, params={'year': 2026}, json=omitted)).status_code == 409
    assert await count(s) == 0
    assert (await s.a.post(s.review_path, params={'year': 2026}, json=body)).status_code == 201
    altered = dict(body, reason='另一个核对原因，不能覆盖原请求')
    assert (await s.a.post(s.review_path, params={'year': 2026}, json=altered)).status_code == 409
    assert await count(s) == 1


@pytest.mark.asyncio
async def test_external_hash_record_stays_pending_original_documents_even_if_signed(review_api):
    s = review_api; body = await form(s)
    link, _ = await mapping(s); await wage(s, link)
    before = await sources(s)
    read = await s.a.get(s.review_path, params={'year': 2026})
    assert read.status_code == 200 and read.json()['status'] == 'PENDING_EXTERNAL_DOCUMENTS'
    assert read.json()['external_documents_pending'] and not read.json()['can_save']
    assert read.json()['configuration_token'] is None and '原件' in read.json()['message']
    response = await s.a.post(s.review_path, params={'year': 2026}, json=body)
    assert response.status_code == 409 and '原件' in response.json()['message']
    assert await count(s) == 0 and await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_annual', ['100', '0'], indirect=True)
async def test_existing_native_legacy_format_keeps_all_positive_and_zero_annual_items(legacy_annual):
    # 明确旧格式兼容样本：复用既有legacy_annual诊断准备，不冒称公司原资料或当前流程自然生成。
    s = legacy_annual
    salary_path = f'/api/v1/hr/employees/{s.eid}/salary-profiles'
    salary = await s.a.get(salary_path); assert salary.status_code == 200
    assert (await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile', json=dict(
        expected_configuration_token=salary.json()['configuration_token'], effective_from='2026-01-01',
        monthly_salary=None, annual_salary='120000', annual_payout_mode='quarterly', monthly_payout_ratio='1'))).status_code == 200
    plans_path = f'/api/v1/hr/employees/{s.eid}/annual-payment-plans'
    previous = await s.a.get(plans_path, params={'year': 2026}); assert previous.status_code == 200
    # 从数据库实际原项目读出金额，测试请求不向核对保存入口提供金额。
    from app.services.annual_opening_native_sources import read_native_opening_wages
    from decimal import Decimal
    async with s.factory() as db:
        native = await read_native_opening_wages(db, s.eid, 2026, '2026-11')
    total = sum((Decimal(wage['candidate_annual_amount']) for wage in native['wages']
        if wage['candidate_annual_amount'] is not None), Decimal(0))
    assert total in (Decimal('0'), Decimal('200'))
    created = await s.a.post(plans_path, params={'year': 2026}, json=dict(
        expected_configuration_token=previous.json()['configuration_token'], month_ratios=[dict(month=12, ratio='1')],
        reason='旧格式原工资本系统来源兼容核对', opening_balance=dict(through_period='2026-11',
        paid_annual=format(total, '.2f'), pending_deductions=[])))
    assert created.status_code == 201
    s.review_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/reviews'
    s.native_api_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/native'
    try:
        body = await form(s)
        candidate, = [row for row in body['confirmations'] if row['item_ids']]
        assert len(candidate['item_ids']) == 2 and not candidate['no_annual_income']
        before = await sources(s)
        saved = await s.a.post(s.review_path, params={'year': 2026}, json=body)
        assert saved.status_code == 201
        assert saved.json()['review']['months'] == [dict(period='2026-11', amount=format(total, '.2f'), wage_count=1)]
        assert await sources(s) == before
    finally:
        async with s.factory() as db:
            for ident in (await db.scalars(select(AnnualOpeningReview.id).where(
                AnnualOpeningReview.employee_id == s.eid).order_by(AnnualOpeningReview.id.desc()))).all():
                await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.id == ident))
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == s.eid))
            await db.commit()


@pytest.mark.asyncio
async def test_real_employee_with_zero_opening_but_no_original_wage_stays_pending(review_api):
    s = review_api; eid = s.native_api_other
    salary = await s.a.get(f'/api/v1/hr/employees/{eid}/salary-profiles'); assert salary.status_code == 200
    assert (await s.a.put(f'/api/v1/hr/employees/{eid}/salary-profile', json=dict(
        expected_configuration_token=salary.json()['configuration_token'], effective_from='2026-01-01',
        monthly_salary=None, annual_salary='120000', annual_payout_mode='quarterly', monthly_payout_ratio='1'))).status_code == 200
    plans_path = f'/api/v1/hr/employees/{eid}/annual-payment-plans'
    old = await s.a.get(plans_path, params={'year': 2026}); assert old.status_code == 200
    assert (await s.a.post(plans_path, params={'year': 2026}, json=dict(
        expected_configuration_token=old.json()['configuration_token'], month_ratios=[dict(month=12, ratio='1')],
        reason='实际无原工资的合成员工，不自动按0确认',
        opening_balance=dict(through_period='2026-11', paid_annual='0', pending_deductions=[])))).status_code == 201
    path = f'/api/v1/hr/employees/{eid}/annual-opening-sources/reviews'
    response = await s.a.get(path, params={'year': 2026})
    assert response.status_code == 200
    value = response.json()
    assert value['status'] == 'NEEDS_ORIGINAL_WAGES' and not value['can_save'] and value['configuration_token'] is None
    assert '不能按0' in value['message']
    submitted = await s.a.post(path, params={'year': 2026}, json=dict(
        plan_id=value['plan_id'], plan_digest=value['plan_digest'], native_read_revision=value['native_read_revision'],
        expected_configuration_token='0' * 64, expected_previous_digest=None, confirmations=[],
        request_key=uuid4().hex, reason='不能借空清单自动核实'))
    assert submitted.status_code == 409
    async with s.factory() as db:
        assert not (await db.scalars(select(AnnualOpeningReview).where(AnnualOpeningReview.employee_id == eid))).all()


@pytest.mark.asyncio
async def test_normal_simultaneous_repeat_submissions_return_one_saved_review(review_api):
    s = review_api; worker = await writer(s); body = await form(s, worker)
    before = await sources(s)
    first, second = await asyncio.gather(
        worker.post(s.review_path, params={'year': 2026}, json=body),
        worker.post(s.review_path, params={'year': 2026}, json=body))
    assert first.status_code == second.status_code == 201
    assert first.json()['id'] == second.json()['id']
    assert sorted([first.json()['idempotent'], second.json()['idempotent']]) == [False, True]
    assert await count(s) == 1 and await sources(s) == before
