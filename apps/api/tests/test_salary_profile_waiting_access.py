"""正常登录在等待员工档案写入时收权，恢复后不能继续用旧权限保存。"""
import asyncio
import pytest
from sqlalchemy import select, text
from app.models.system import Employee
from tests.test_salary_profile_history import salary_state, history, FULL
from tests.test_personnel_field_visibility import personnel_state
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role
from tests.test_training_write_access import wait_for_holder


async def revoke_payroll_read_while_waiting(s, blocker, pending, write_permission):
    holder_pid = await blocker.scalar(text('SELECT pg_backend_pid()'))
    await wait_for_holder(s, holder_pid, pending)
    changed = await patch_role(s.a, s.rid, {'permission_codes': [write_permission]})
    assert changed.status_code == 200
    assert not pending.done()


async def read_after_payroll_read_revocation(s, worker, write_permission):
    limited, login = await s.login()
    assert login.status_code == 200 and limited.cookies['session_id'] != worker.cookies['session_id']
    me = await limited.get('/api/v1/auth/me')
    assert me.status_code == 200
    identity = me.json()
    assert identity['user_id'] == s.uid and not identity['is_super']
    assert identity['permissions'] == [write_permission]
    assert identity['field_visibility']['payroll:view_amount']['payroll'] == 'visible'

    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] not in {
        worker.cookies['session_id'], limited.cookies['session_id']}
    return reader


@pytest.mark.asyncio
@pytest.mark.parametrize('revoke', [False, True, 'payroll_read'])
async def test_waiting_salary_save_checks_current_access(salary_state, revoke):
    s = salary_state
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'self'})).status_code == 200
    employee = await role_login(s, ['payroll:read', 'salary:write'], FULL)
    token = (await history(employee, s.eid))['configuration_token']
    if revoke == 'payroll_read':
        before = await history(s.a, s.eid)
    blocker = s.factory()
    await blocker.begin()
    await blocker.execute(select(Employee.id).where(Employee.id == s.eid).with_for_update())
    pending = asyncio.create_task(employee.put(f'/api/v1/hr/employees/{s.eid}/salary-profile', json={
        'expected_configuration_token': token, 'effective_from': '2026-11-01', 'monthly_salary': '21750'}))
    try:
        async def wait_for_lock():
            for _ in range(200):
                async with s.factory() as db:
                    waiting = await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
                if waiting >= 1:
                    return
                await asyncio.sleep(.025)
            raise AssertionError('薪资保存没有实际进入员工档案等待')
        await asyncio.wait_for(wait_for_lock(), 10)
        assert not pending.done()
        if revoke == 'payroll_read':
            await revoke_payroll_read_while_waiting(s, blocker, pending, 'salary:write')
        elif revoke:
            result = await patch_role(s.a, s.rid, {'permission_codes': ['payroll:read']})
            assert result.status_code == 200
    finally:
        await blocker.rollback()
        await blocker.close()
        response = await pending
    assert response.status_code == (401 if revoke else 200)
    assert (await history(s.a, s.eid))['total'] == (0 if revoke else 1)
    if revoke == 'payroll_read':
        reader = await read_after_payroll_read_revocation(s, employee, 'salary:write')
        assert await history(reader, s.eid) == before
