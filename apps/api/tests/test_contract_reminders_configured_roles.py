"""在服务器用普通授权账号设置和接收合同提醒。"""
from datetime import date

import pytest

from app.services.contract_reminders import MANAGE, READ, RECEIVE
from tests.test_contract_reminders import accounts, contract_directory_reads, demo, run_check, URL
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_authorized_hr_sets_days_and_receives_company_reminders(demo):
    s = demo
    hr = await role_login(s, [READ, MANAGE, RECEIVE], {})
    identity = await hr.get('/api/v1/auth/me')
    assert identity.status_code == 200 and identity.json()['is_super'] is False
    before = await hr.get(URL + '/settings')
    assert before.status_code == 200 and before.json() == {'enabled': False, 'advance_days': 30}

    settings = {'enabled': True, 'advance_days': 7}
    saved = await hr.put(URL + '/settings', json=settings)
    assert saved.status_code == 200 and saved.json() == settings
    assert (await hr.get(URL + '/settings')).json() == settings
    assert await run_check(s, date.fromisoformat(s.cd_end)) >= 2

    messages = await hr.get(URL)
    assert messages.status_code == 200
    recipient_contracts = {r['contract_id']: r for r in messages.json()['items']}
    assert set(s.cd_contracts) <= set(recipient_contracts)
    assert all(not recipient_contracts[c]['read'] for c in s.cd_contracts)
    marked = await hr.post(f'{URL}/{s.cd_contracts[0]}/read')
    assert marked.status_code == 200 and marked.json()['read']
    messages = await hr.get(URL)
    read_contracts = {r['contract_id'] for r in messages.json()['items'] if r['read']}
    assert read_contracts == {s.cd_contracts[0]}
