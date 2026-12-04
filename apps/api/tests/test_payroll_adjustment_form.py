"""两位薪资专员同时打开同一份已锁工资时，只采用一次已核对的调整。"""
import asyncio
from decimal import Decimal

import pytest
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
    correction = dict(adjust_type='reversal', amount='-1.25', reason='另一次独立核对',
                      expected_last_adjustment_id=after['adjustments'][0]['id'])
    assert (await s.b.post(path + '/adjustments', json=correction)).status_code == 201
    final = (await s.a.get(path)).json()
    assert len(final['adjustments']) == 2 and Decimal(final['final_net_pay']) == Decimal(initial['net_pay']) + Decimal('13.75')
