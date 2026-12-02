"""合同到期提醒只发给负责该员工的 HR；关停、重试和更换职责后按当前设置办理。"""
import asyncio
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.contract_reminder import ContractReminder, ContractReminderEvent, ContractReminderSetting
from app.models.hr import Contract
from app.models.system import Employee
from app.services.contract_reminders import MANAGE, READ, RECEIVE, check_contracts, process_due_reminders
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login

URL = '/api/v1/hr/contract-reminders'


@pytest_asyncio.fixture
async def demo(contract_directory_reads):
    s = contract_directory_reads
    assert (await s.a.get(URL+'/settings')).json() == {'enabled': False, 'advance_days': 30}
    yield s
    async with s.factory.begin() as db:
        await db.execute(delete(ContractReminderSetting))


async def run_check(s, day):
    async with s.factory.begin() as db:
        return await check_contracts(db, today=day)


@pytest.mark.asyncio
async def test_daily_delivery_is_atomic_scoped_and_once(demo):
    s = demo
    day = date.fromisoformat(s.cd_end) - timedelta(days=5)
    reader = await role_login(s, [READ, RECEIVE], {})
    assert (await reader.put(URL+'/settings', json={'enabled': True, 'advance_days': 5})).status_code == 403
    assert await run_check(s, day) == 0
    assert (await s.a.put(URL+'/settings', json={'enabled': True, 'advance_days': 5})).status_code == 200
    assert await run_check(s, day-timedelta(days=1)) == 0
    # 模拟检查事务未保存，重启后两次同时检查均能安全完成。
    async with s.factory() as db:
        assert await check_contracts(db, today=day) >= 2
        await db.rollback()
    counts = await asyncio.gather(run_check(s, day), run_check(s, day))
    assert min(counts) == 0 and max(counts) >= 2
    assert await run_check(s, day+timedelta(days=1)) == 0
    original = (await reader.get(URL)).json()
    assert set(s.cd_contracts) <= {x['contract_id'] for x in original['items']}
    assert (await reader.post(f'{URL}/{s.cd_contracts[0]}/read')).json()['read']
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'dept'})).status_code == 200
    reader, login = await s.login()
    assert login.status_code == 200
    rows = (await reader.get(URL)).json()
    assert rows['total'] == 1 and rows['items'][0]['read'] and rows['items'][0]['employee_name'] == '目录合同隔离员工0'
    assert (await reader.post(f'{URL}/{s.cd_contracts[1]}/read')).status_code == 404
    read_only = await role_login(s, [READ], {})
    assert (await read_only.get(URL)).status_code == 403
    async with s.factory() as db:
        assert len((await db.scalars(select(ContractReminder).where(ContractReminder.user_id == s.uid))).all()) == 2


@pytest.mark.asyncio
async def test_days_enabled_terminations_and_current_recipients(demo, monkeypatch):
    from app.services import contract_reminders
    s = demo
    day = date.fromisoformat(s.cd_end)
    monkeypatch.setattr(contract_reminders, 'shanghai_today', lambda: day)
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'dept'})).status_code == 200
    reader = await role_login(s, [READ, RECEIVE], {})
    config = {'enabled': True, 'advance_days': 2}
    assert (await s.a.put(URL+'/settings', json={'enabled':True, 'advance_days':181})).status_code == 422
    assert (await s.a.put(URL+'/settings', json=config)).status_code == 200
    async with s.factory.begin() as db:
        c=await db.get(Contract,s.cd_contracts[0]);c.terminated=True
    await process_due_reminders(s.factory)
    assert (await reader.get(URL)).json() == {'total':0, 'items':[]}
    async with s.factory() as db:
        assert await db.get(ContractReminderEvent, s.cd_contracts[0]) is None
        assert await db.get(ContractReminderEvent, s.cd_contracts[1]) is None
    assert (await s.a.put(URL+'/settings', json={**config,'enabled':False})).status_code == 200
    async with s.factory.begin() as db:
        c=await db.get(Contract,s.cd_contracts[0]);c.terminated=False
    await process_due_reminders(s.factory)
    assert (await reader.get(URL)).json()['total'] == 0
    assert (await s.a.put(URL+'/settings', json=config)).status_code == 200
    await process_due_reminders(s.factory)
    assert (await reader.get(URL)).json()['total'] == 1
    manager = await role_login(s, [READ, MANAGE], {})
    assert (await manager.get(URL+'/settings')).json() == config
    assert (await manager.get(URL)).status_code == 403


@pytest.mark.asyncio
async def test_application_startup_delivers_due_contract_and_skips_expired(demo, monkeypatch):
    from app.main import app
    from app.services import contract_reminders, personnel_effect_clock

    s = demo
    day = date.fromisoformat(s.cd_end)
    monkeypatch.setattr(contract_reminders, 'shanghai_today', lambda: day)
    monkeypatch.setattr(personnel_effect_clock, 'get_sessionmaker', lambda: s.factory)
    async with s.factory.begin() as db:
        ended = await db.get(Contract, s.cd_contracts[0])
        ended.end_date = day - timedelta(days=1)
    await role_login(s, [READ, RECEIVE], {})
    assert (await s.a.put(URL+'/settings', json={'enabled':True, 'advance_days':1})).status_code == 200

    async with app.router.lifespan_context(app):
        async with asyncio.timeout(60):
            while True:
                async with s.factory() as db:
                    state = await db.get(ContractReminderSetting, 1)
                    if state.last_checked_on == day:
                        break
                await asyncio.sleep(0.1)
    async with s.factory() as db:
        assert await db.get(ContractReminderEvent, s.cd_contracts[0]) is None
        assert await db.get(ContractReminder, (s.cd_contracts[1], s.uid)) is not None
        assert await db.get(ContractReminder, (s.cd_contracts[1], s.aid)) is None
    assert (await s.a.get(URL)).status_code == 403
