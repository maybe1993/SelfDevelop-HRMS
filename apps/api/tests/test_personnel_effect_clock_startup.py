"""服务器启动后主动补办已到期的人事安排。"""
import asyncio
from datetime import timedelta

import pytest

from app.main import app
from app.services import personnel_approval_effects, personnel_effect_clock
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import training_flow_case
from tests.test_personnel_approval_effects import act, detail, personnel_case, state, submit


@pytest.mark.asyncio
async def test_server_start_applies_an_overdue_approved_transfer_once(personnel_case, monkeypatch):
    s = personnel_case
    scheduled = personnel_approval_effects.shanghai_today() + timedelta(days=2)
    instance_id = await submit(s, 'transfer', day=scheduled)
    assert (await act(s, instance_id)).status_code == 200
    assert (await detail(s, instance_id))['personnel_effect']['status'] == 'pending'
    # 只在本例推进业务日期并绑定隔离数据库，使用应用真实的启动入口。
    monkeypatch.setattr(personnel_approval_effects, 'shanghai_today', lambda: scheduled + timedelta(days=1))
    monkeypatch.setattr(personnel_effect_clock, 'get_sessionmaker', lambda: s.factory)
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(30):
            while (await detail(s, instance_id))['personnel_effect']['status'] != 'applied':
                await asyncio.sleep(0.1)
    after = await state(s)
    matching = [entry for entry in after['lifecycle_event'].values()
                if entry['approval_instance_id'] == instance_id]
    assert len(matching) == 1 and matching[0]['effective_date'] == scheduled
    await personnel_effect_clock.process_due_changes()
    assert (await state(s)) == after


@pytest.mark.asyncio
async def test_employee_reads_only_own_personnel_changes_after_account_reassignment(personnel_case):
    from tests.rbac_client import patch_user

    s = personnel_case
    instance_id = await submit(s, 'transfer', day=personnel_approval_effects.shanghai_today() + timedelta(days=2))
    assert (await act(s, instance_id)).status_code == 200
    original = await detail(s, instance_id)
    assert original['form']['target_department_name']
    assert all(not key.startswith('_') for key in original['form'])
    assert 'cancellation_reason' not in original['personnel_effect']
    changed = await patch_user(s.admin, s.uid, {'employee_id': s.people[2]})
    assert changed.status_code == 200
    user, login = await s.login()
    assert login.status_code == 200
    page = await user.get('/api/v1/my/requests/page')
    assert page.status_code == 200 and page.json()['total'] == 0
    assert (await user.get(f'/api/v1/my/requests/{instance_id}')).status_code == 404
