"""两位薪资专员同时打开同一份已锁工资时，只采用一次已核对的调整。"""
import asyncio
from decimal import Decimal

import pytest
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions, read_state


@pytest.mark.asyncio
async def test_two_adjustments_based_on_same_read_apply_once(payroll_transactions):
    s = payroll_transactions
    task = s.tids[0]
    assert (await s.a.post(f'/api/v1/payroll/tasks/{task}/lock', json={})).status_code == 200
    listing = (await s.a.get(f'/api/v1/payroll/tasks/{task}/details')).json()
    detail_id = listing['items'][0]['id']
    path = f'/api/v1/payroll/details/{detail_id}'
    initial = (await s.a.get(path)).json()
    original = await read_state(s)
    body = dict(adjust_type='supplement', amount='15', reason='11月甲部3件，已核对实发差额', expected_last_adjustment_id=0)
    responses = await asyncio.gather(*[client.post(path + '/adjustments', json=body) for client in (s.a, s.b)])
    assert sorted(r.status_code for r in responses) == [201, 409]
    after = (await s.b.get(path)).json()
    assert len(after['adjustments']) == 1 and after['adjustments'][0]['reason'] == body['reason']
    assert all(initial[k] == after[k] for k in ('gross_pay', 'tax', 'net_pay', 'items'))
    assert Decimal(after['final_net_pay']) == Decimal(initial['net_pay']) + 15
    assert (await read_state(s))['ledger'] == original['ledger']
    legacy = {key: value for key, value in body.items() if key != 'expected_last_adjustment_id'}
    for request in (legacy, {**legacy, 'expected_last_adjustment_id': None}):
        rejected = await s.a.post(path + '/adjustments', json=request)
        assert rejected.status_code == 409 and rejected.json()['code'] == 'PAYROLL_ADJUSTMENT_CHANGED'
        independent, auth = await s.login(is_admin=True)
        assert auth.status_code == 200 and independent.cookies['session_id'] != s.a.cookies['session_id']
        assert (await independent.get(path)).json() == (await s.a.get(path)).json()
        assert (await independent.get(path)).json()['adjustments'] == after['adjustments']
        assert (await read_state(s))['ledger'] == original['ledger']
    correction = dict(adjust_type='reversal', amount='-1.25', reason='另一次独立核对',
                      expected_last_adjustment_id=after['adjustments'][0]['id'])
    assert (await s.b.post(path + '/adjustments', json=correction)).status_code == 201
    final = (await s.a.get(path)).json()
    assert len(final['adjustments']) == 2 and Decimal(final['final_net_pay']) == Decimal(initial['net_pay']) + Decimal('13.75')

    assert (await patch_role(s.a, s.rid, {'permission_codes': ['portal:access']})).status_code == 200
    assert (await patch_user(s.a, s.uid, {'employee_id': s.eid})).status_code == 200
    try:
        worker, login = await s.login()
        assert login.status_code == 200
        own_path = f'/api/v1/payroll/my/payslips/{detail_id}'
        assert (await worker.get(own_path)).status_code == 404
        assert (await s.a.post(path + '/payslip', json={})).status_code == 201
        receipt = await worker.get(own_path)
        assert receipt.status_code == 200, receipt.text
        personal = receipt.json()
        assert personal['net_pay'] == initial['net_pay'] and personal['final_net_pay'] == final['final_net_pay']
        assert [(row['type'], Decimal(row['amount']), row['reason']) for row in personal['adjustments']] == [
            ('supplement', Decimal('15'), body['reason']), ('reversal', Decimal('-1.25'), correction['reason'])]
        assert not personal['acknowledged']
    finally:
        assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200


@pytest.mark.asyncio
async def test_adjustment_read_and_amount_match_before_totals_change(payroll_transactions):
    from tests.test_insurance_piecework_visibility import role_login
    s = payroll_transactions
    task = s.tids[0]
    assert (await s.a.post(f'/api/v1/payroll/tasks/{task}/lock', json={})).status_code == 200
    listing = (await s.a.get(f'/api/v1/payroll/tasks/{task}/details')).json()
    detail_id = listing['items'][0]['id']
    path = f'/api/v1/payroll/details/{detail_id}'
    initial = (await s.a.get(path)).json()
    original = await read_state(s)
    fields = {'payroll:view_amount': {'payroll':'visible'}}
    without_read = await role_login(s, ['payroll:adjust'], fields)
    body = dict(adjust_type='supplement', amount='15', reason='核定补发', expected_last_adjustment_id=0)
    assert (await without_read.post(path + '/adjustments', json=body)).status_code == 403
    worker = await role_login(s, ['payroll:adjust', 'payroll:read'], fields)
    for direction, amount in [('reversal', '1'), ('supplement', '-1'), ('supplement', '0.001')]:
        denied = await worker.post(path + '/adjustments', json={**body, 'amount': amount, 'adjust_type': direction})
        assert denied.status_code == 422 and denied.json()['code'] == 'PAYROLL_ADJUSTMENT_AMOUNT'
    reader, auth = await s.login(is_admin=True)
    assert auth.status_code == 200 and (await reader.get(path)).json() == initial
    assert (await read_state(s))['ledger'] == original['ledger']
    first = await worker.post(path + '/adjustments', json=body)
    assert first.status_code == 201, first.text
    second = await worker.post(path + '/adjustments', json=dict(
        adjust_type='reversal', amount='-1.25', reason='另行核定扣回', expected_last_adjustment_id=first.json()['id']))
    assert second.status_code == 201
    for client in (worker, reader):
        listed = next(row for row in (await client.get('/api/v1/payroll/tasks')).json() if row['id'] == task)
        assert listed['employee_count'] == 1 and Decimal(listed['total_tax']) == Decimal(initial['tax'])
        assert Decimal(listed['total_net']) == Decimal(initial['net_pay']) + Decimal('13.75')
        assert Decimal(listed['total_net']) == Decimal((await client.get(path)).json()['final_net_pay'])
    hidden = await role_login(s, ['payroll:read'], {})
    masked = next(row for row in (await hidden.get('/api/v1/payroll/tasks')).json() if row['id'] == task)
    assert masked['total_net'] == masked['total_tax'] == '***'
    assert (await read_state(s))['ledger'] == original['ledger']
