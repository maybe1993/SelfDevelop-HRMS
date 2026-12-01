"""员工从普通请假和调休快捷入口看到同一天的同一笔可用额度。"""
from datetime import date
from decimal import Decimal

import pytest

from tests.test_approval_completion import completion, requests_sample, sample  # noqa: F401
from tests.test_comp_credit_flow import credit, kind, request


@pytest.mark.asyncio
async def test_both_personal_entries_follow_reservations_expiry_and_carryover(completion):
    s = completion
    comp = await kind(s, expiry_months=1)
    await credit(s, comp, date(2026, 10, 2), 30)
    await credit(s, comp, date(2026, 10, 3), 30)

    async def expect_balance(day, hours):
        params = {'on_date': day}
        shortcut = await s.client.get('/api/v1/my/comp-leave-types', params=params)
        regular = await s.client.get('/api/v1/my/leave-types', params=params)
        assert shortcut.status_code == regular.status_code == 200
        assert shortcut.json()['on_date'] == regular.json()['on_date'] == day
        [first] = shortcut.json()['items']
        [second] = [r for r in regular.json()['items'] if r['special_kind'] == 'compensatory']
        for field in ('key', 'name', 'remaining_amount', 'balance_unit', 'balance_step',
                      'allow_overdraft', 'overdraft_limit'):
            assert first[field] == second[field]
        assert second['balance_state'] == 'available' and second['balance_unit'] == 'hour'
        assert Decimal(str(second['remaining_amount'])) == Decimal(hours)

    await expect_balance('2026-11-02', '1')
    reserved = await request(s, comp, date(2026, 11, 2))
    assert reserved.status_code == 201, reserved.text
    await expect_balance('2026-11-03', '.5')
    await expect_balance('2026-11-04', '0')
    await credit(s, comp, date(2026, 12, 31), 90)
    await expect_balance('2027-01-01', '1.5')
