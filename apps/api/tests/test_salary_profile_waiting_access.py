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

@pytest.mark.asyncio
@pytest.mark.parametrize('revoke', [False, True])
async def test_waiting_salary_save_checks_current_access(salary_state, revoke):
    s = salary_state
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'self'})).status_code == 200
    employee = await role_login(s, ['payroll:read', 'salary:write'], FULL)
    token = (await history(employee, s.eid))['configuration_token']
    blocker = s.factory()
    await blocker.begin()
    await blocker.execute(select(Employee.id).where(Employee.id == s.eid).with_for_update())
    pending = asyncio.create_task(employee.put(f'/api/v1/hr/employees/{s.eid}/salary-profile', json={
        'expected_configuration_token': token, 'effective_from': '2026-11-01', 'monthly_salary': '21750'}))
    try:
        async def wait_for_lock():
            for _ in range(200):
                async with s.factory() as db:
                    waiting = await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR UPDATE%'"))
                if waiting >= 1:
                    return
                await asyncio.sleep(.025)
            raise AssertionError('薪资保存没有实际进入员工档案等待')
        await asyncio.wait_for(wait_for_lock(), 10)
        assert not pending.done()
        if revoke:
            result = await patch_role(s.a, s.rid, {'permission_codes': ['payroll:read']})
            assert result.status_code == 200
    finally:
        await blocker.rollback()
        await blocker.close()
        response = await pending
    assert response.status_code == (401 if revoke else 200)
    assert (await history(s.a, s.eid))['total'] == (0 if revoke else 1)
