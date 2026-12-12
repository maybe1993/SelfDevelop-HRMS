"""薪资档案与发放安排。撤掉查看权限后不能再保存旧表单。"""
import pytest

from tests.test_hs02_sessions import accounts
from tests.test_personnel_field_visibility import personnel_state
from tests.test_annual_payment_plans import annual_state, url, payload
from tests.test_salary_profile_history import salary_state, FULL
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
@pytest.mark.parametrize('plan', [False, True], ids=['salary', 'annual-plan'])
async def test_salary_setup_requires_read_and_write(annual_state, plan):
    s = annual_state
    base = f'/api/v1/hr/employees/{s.eid}/salary-profile'
    read_url = url(s.eid) if plan else base + 's'
    save_url = url(s.eid) if plan else base
    method, expected = ('POST', 201) if plan else ('PUT', 200)
    permissions = ['payroll:read', 'salary:write']
    editor = await role_login(s, permissions, FULL)
    previous = await editor.get(read_url)
    assert previous.status_code == 200
    token = previous.json()['configuration_token']
    data = payload(token) if plan else dict(expected_configuration_token=token,
        effective_from='2026-12-01', monthly_salary='21750')
    old = (await s.a.get(read_url)).json()
    restricted = await role_login(s, ['salary:write'], FULL)
    assert (await restricted.get(read_url)).status_code == 403
    refused = await restricted.request(method, save_url, json=data)
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] != restricted.cookies['session_id']
    after = await reader.get(read_url)
    assert after.status_code == 200
    assert (refused.status_code, after.json() == old) == (403, True)
    restored = await role_login(s, permissions, FULL)
    result = await restored.request(method, save_url, json=data)
    assert result.status_code == expected
    updated = await reader.get(read_url)
    assert updated.status_code == 200 and updated.json()['total'] == old['total'] + 1
