"""普通 HR 角色从配置到收件的完整办理，核对四个新增入口。"""
from datetime import date

import pytest
from sqlalchemy import delete

from app.models.contract_reminder import ContractReminderSetting
from app.services.contract_reminders import MANAGE, READ, RECEIVE, check_contracts
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_hr_sets_company_reminders_and_reads_only_assigned_contracts(contract_directory_reads):
    s = contract_directory_reads
    path = '/api/v1/hr/contract-reminders'
    try:
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
        hr = await role_login(s, [READ, MANAGE, RECEIVE], {})
        me = (await hr.get('/api/v1/auth/me')).json()
        assert me['is_super'] is False and me['user_id'] == s.uid
        assert (await hr.get(path+'/settings')).json() == {'enabled': False, 'advance_days': 30}
        configured = {'enabled': True, 'advance_days': 7}
        assert (await hr.put(path+'/settings', json=configured)).json() == configured
        assert (await hr.get(path+'/settings')).json() == configured
        async with s.factory.begin() as db:
            await check_contracts(db, today=date.fromisoformat(s.cd_end))
        inbox = (await hr.get(path)).json()
        assert inbox['total'] == 1
        notice = inbox['items'][0]
        assert notice['contract_id'] == s.cd_contracts[0] and notice['read'] is False
        assert (await hr.post(f'{path}/{notice["contract_id"]}/read')).json() == {'read': True}
        assert (await hr.get(path)).json()['items'][0]['read'] is True
        assert (await hr.put(path+'/settings', json={**configured, 'enabled': False})).status_code == 200
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(ContractReminderSetting))
