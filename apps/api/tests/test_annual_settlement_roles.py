"""核对普通薪资角色办理原任期余款和年度多发款所需的查看权限。"""
import pytest

from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api
from tests.test_annual_balances_api import balances, body as review
from tests.test_annual_recoveries_api import (
    overpaid, registration, create, event_path, receipt, original_wages,
)
from tests.test_annual_recovery_payroll import recoverable
from tests.test_annual_recheck_payroll import path, body as reassess
from tests.test_insurance_piecework_visibility import role_login


async def check_access(s, read_url, save_url, payload):
    visible = {'payroll:view_amount': {'payroll': 'visible'}}
    wages = await original_wages(s)
    before = await s.a.get(read_url)
    assert before.status_code == 200
    limited = await role_login(s, ['payroll:adjust'], visible)
    assert (await limited.get(read_url)).status_code == 403
    refused = await limited.post(save_url, json=payload)
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] != limited.cookies['session_id']
    after = await reader.get(read_url)
    assert after.status_code == 200
    assert (refused.status_code, after.json() == before.json(), await original_wages(s) == wages) == (403, True, True)
    writer = await role_login(s, ['payroll:read', 'payroll:adjust'], visible)
    assert (await writer.get(read_url)).status_code == 200
    saved = await writer.post(save_url, json=payload)
    assert saved.status_code == 201 and not saved.json()['idempotent']
    updated = await reader.get(read_url)
    assert updated.status_code == 200 and updated.json() != before.json()
    assert (await writer.post(save_url, json=payload)).json()['idempotent']
    assert (await reader.get(read_url)).json() == updated.json()
    assert await original_wages(s) == wages


@pytest.mark.asyncio
async def test_review_balance_requires_read(balances):
    s = balances
    await check_access(s, s.balance_path, s.balance_path, await review(s))


@pytest.mark.asyncio
async def test_register_overpayment_requires_read(overpaid):
    s = overpaid
    url = s.recovery_path + '?year=2026'
    await check_access(s, url, url, await registration(s))


@pytest.mark.asyncio
async def test_receive_overpayment_requires_read(overpaid):
    s = overpaid
    rid, _ = await create(s)
    await check_access(s, s.recovery_path + '?year=2026', event_path(s, rid), await receipt(s))


@pytest.mark.asyncio
async def test_recheck_overpayment_requires_read(recoverable):
    s = recoverable
    await check_access(s, s.recovery_path + '?year=2026', path(s), await reassess(s))
