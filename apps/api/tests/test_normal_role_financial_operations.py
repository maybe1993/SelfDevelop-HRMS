"""用按职责授权的实际账号办理工资、合同和员工撤回。"""
from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from tests.test_annual_balances_api import balances, body as balance_event, social_balance
from tests.test_annual_payroll_api import annual_api, get_detail, trial
from tests.test_annual_recoveries_api import overpaid, event_path, receipt, registration, original_wages, state
from tests.test_annual_recovery_payroll import recoverable, debt, original_november
from tests.test_annual_recheck_payroll import body as reassessment, path as reassessment_path
from tests.test_contract_directory_read_real_role import contract_directory_reads, FULL as CONTRACT_FIELDS
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login
from tests.test_normal_role_business_actions import confirm_actor, record
from tests.test_payroll_transactions import payroll_transactions
from tests.test_piecework import piecework_state, ROOT, approve, payload, submit
from tests.test_portal_remaining_waiting_sessions import portal_remaining_writer, concurrent_requests
from tests.test_salary_profile_history import save as save_profile

PAY_FIELDS = {'payroll:view_amount': {'payroll': 'visible'}}


@pytest.mark.asyncio
async def test_payroll_specialist_revises_salary_plan_and_runs_draft(annual_api):
    s = annual_api
    actor = await role_login(s, ['payroll:read', 'salary:write', 'payroll:calculate'], PAY_FIELDS)
    scope = await confirm_actor(actor)
    saved = await save_profile(actor, s.eid, effective_from='2026-11-01', monthly_salary=None,
                               annual_salary='108000', annual_payout_mode='quarterly', monthly_payout_ratio='1')
    assert saved.status_code == 200, saved.text
    record('change_salary_standard', saved, scope)
    path = f'/api/v1/hr/employees/{s.eid}/annual-payment-plans'
    old = (await actor.get(path, params={'year': 2026})).json()
    choice = [{'month': 10, 'ratio': '0.5'}, {'month': 12, 'ratio': '0.5'}]
    result = await actor.post(path, params={'year': 2026}, json={
        'expected_configuration_token': old['configuration_token'], 'month_ratios': choice, 'reason': '演示员工年度发放安排'})
    assert result.status_code == 201, result.text
    current = (await actor.get(path, params={'year': 2026})).json()
    assert current['configuration_token'] != old['configuration_token']
    record('set_annual_payment_months', result, scope)
    result = await trial(s, client=actor)
    assert result.status_code == 200, result.text
    detail = await get_detail(s, result.json()['task_id'])
    assert detail.employee_id == s.eid and detail.annual_payroll_basis
    record('calculate_monthly_payroll', result, scope)


@pytest.mark.asyncio
async def test_payroll_specialist_confirms_employee_balance(balances):
    s = balances
    actor = await role_login(s, ['payroll:read', 'payroll:adjust'], PAY_FIELDS)
    scope = await confirm_actor(actor)
    response = await actor.post(s.balance_path, json=await balance_event(s))
    assert response.status_code == 201, response.text
    assert (await social_balance(s))['remaining'] == '500.00'
    record('confirm_outstanding_employee_balance', response, scope)


@pytest.mark.asyncio
async def test_payroll_specialist_records_recovery_and_receipt(overpaid):
    s = overpaid
    actor = await role_login(s, ['payroll:read', 'payroll:adjust'], PAY_FIELDS)
    scope = await confirm_actor(actor)
    saved = await actor.post(s.recovery_path, params={'year': 2026}, json=await registration(s))
    assert saved.status_code == 201, saved.text
    record('record_overpayment', saved, scope)
    response = await actor.post(event_path(s, saved.json()['id']), json=await receipt(s))
    assert response.status_code == 201, response.text
    balance = (await state(s, actor))['books'][0]['state']['balance']
    assert balance['remaining'] == '50.00' and balance['received'] == '20.00'
    assert await original_wages(s) == s.original_recovery_wages
    record('record_overpayment_repayment', response, scope)


@pytest.mark.asyncio
async def test_payroll_specialist_reassesses_recoverable_amount(recoverable):
    s = recoverable
    actor = await role_login(s, ['payroll:read', 'payroll:adjust'], PAY_FIELDS)
    scope = await confirm_actor(actor)
    saved = await actor.post(reassessment_path(s), json=await reassessment(s))
    assert saved.status_code == 201, saved.text
    assert (await debt(s))['books'][0]['state']['assessment']['receivable_amount'] == '40.00'
    assert await original_november(s) == s.original_november
    record('reassess_amount_to_collect', saved, scope)


@pytest.mark.asyncio
async def test_payroll_specialist_appends_tax_changes(payroll_transactions):
    s = payroll_transactions
    actor = await role_login(s, ['payroll:read', 'payroll:write'], PAY_FIELDS)
    scope = await confirm_actor(actor)
    async with s.factory() as db:
        old = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid,
                                                            PayrollTaxInput.period == '2026-11'))
        policy = await db.get(PayrollTaxPolicy, old.policy_id)
        original_id, old_parameters = old.id, deepcopy(old.parameters)
        new_parameters = deepcopy(policy.parameters)
        new_parameters['monthly_threshold'] = '6000'
    policy = await actor.post('/api/v1/payroll/tax/policies', json={
        'name': '演示政策'+uuid4().hex[:8], 'effective_from': '2026-01-01',
        'parameters': new_parameters, 'source': '演示个税政策核对'})
    assert policy.status_code == 201, policy.text
    record('save_tax_policy', policy, scope)
    result = await actor.post('/api/v1/payroll/tax/inputs', json={'employee_id': s.eid,
        'period': '2026-11', 'policy_id': policy.json()['id'], 'parameters': old_parameters, 'reason': '演示采用新政策'})
    assert result.status_code == 201 and result.json()['version'] == 2, result.text
    async with s.factory() as db:
        assert (await db.get(PayrollTaxInput, original_id)).parameters == old_parameters
    record('register_employee_monthly_tax', result, scope)


@pytest.mark.asyncio
async def test_piecework_entry_and_review_by_authorized_roles(piecework_state):
    s = piecework_state
    actor = s.worker
    scope = await confirm_actor(actor)
    body = payload(s)
    body['entries'][0]['expected_version_id'] = None
    added = await actor.post(ROOT+'/batches', json=body)
    assert added.status_code == 201, added.text
    added_id = added.json()['version_ids'][0]
    original = await actor.get(f'{ROOT}/versions/{added_id}')
    assert original.status_code == 200 and original.json()['created_by'] == s.uid
    record('enter_piecework', added, scope)
    other_entry = payload(s)
    other_entry['period'] = '2026-12'
    other_id = await submit(s, body=other_entry)
    approved = await approve(s, other_id, client=actor)
    assert approved.status_code == 200, approved.text
    view = (await actor.get(f'{ROOT}/versions/{other_id}')).json()
    assert view['review']['actor_id'] == s.uid and view['created_by'] != s.uid
    assert Decimal(view['amount']) > 0 and view['status'] == 'approved'
    record('review_other_person_piecework', approved, scope)


@pytest.mark.asyncio
async def test_hr_corrects_contract_end_date(contract_directory_reads):
    s = contract_directory_reads
    actor = await role_login(s, ['employee:read', 'employee:write'], CONTRACT_FIELDS)
    scope = await confirm_actor(actor)
    url = f'/api/v1/hr/contracts/{s.cd_contracts[0]}'
    response = await actor.put(url, json={'start_date': s.cd_end})
    assert response.status_code == 200, response.text
    history = (await actor.get(url+'/history')).json()
    assert history['total'] == 1 and history['items'][0]['after_terms']['start_date'] == s.cd_end
    record('edit_employment_contract', response, scope)


@pytest.mark.asyncio
async def test_employee_withdraws_pending_request(portal_remaining_writer):
    s = portal_remaining_writer
    actor = s.p4_worker
    scope = await confirm_actor(actor)
    path = f'/api/v1/my/requests/{s.p4_instance}'
    response = await actor.post(path+'/withdraw', json={'reason':'演示员工本人撤回'})
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'withdrawn'
    record('withdraw_own_request', response, scope)
