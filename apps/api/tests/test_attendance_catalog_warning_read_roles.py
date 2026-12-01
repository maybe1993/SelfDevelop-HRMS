"""共享考勤目录、说明及已启用预警查询；正常资料与人员范围分别检查。"""
import pytest

from tests.rbac_client import patch_user
from tests.named_version_waiting_helpers import (
    accounts, payroll_transactions, day_period_writer, named_version_writer,  # noqa: F401
    VERSION_DAY, named_version_state, post_ok,
)
from tests.test_day_period_waiting_access import day_period_command, day_period_state
from tests.test_schedule_named_versions_waiting_access import schedule_named_writer, schedule_version_command
from tests.test_attendance_core_read_roles import login_reader


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['holidays', 'shifts', 'leave-types'])
async def test_shared_attendance_catalog_has_function_gate_without_personal_data(day_period_writer, kind):
    s = day_period_writer
    path = '/api/v1/attendance/' + kind
    params = {}
    if kind == 'holidays':
        command, body, status = day_period_command(s, 'holidays')
        await post_ok(s.admin, command, body, status)
        params = dict(year=s.dp_holidays[0].year)
    before = await day_period_state(s)
    company = await login_reader(s, ['attendance:read'])
    response = await company.get(path, params=params)
    assert response.status_code == 200
    expected = response.json()
    assert isinstance(expected, list) and expected
    if kind == 'holidays':
        assert str(s.dp_holidays[0]) in {row['holiday_date'] for row in expected}
    elif kind == 'leave-types':
        assert 'personal' in {row['key'] for row in expected}
    else:
        assert all('employee_id' not in row for row in expected)
    limited = await login_reader(s, ['attendance:read'], 'self')
    response = await limited.get(path, params=params)
    assert response.status_code == 200 and response.json() == expected
    denied = await login_reader(s, ['portal:access'])
    assert (await denied.get(path, params=params)).status_code == 403
    assert await day_period_state(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['capabilities', 'day-catalog'])
async def test_portal_can_read_common_attendance_guidance_without_manager_access(day_period_writer, kind):
    s = day_period_writer
    path = '/api/v1/attendance/settings/' + ('capabilities' if kind == 'capabilities' else 'day-policies/catalog')
    before = await day_period_state(s)
    employee = await login_reader(s, ['portal:access'], 'self')
    response = await employee.get(path)
    assert response.status_code == 200
    expected = response.json()
    assert isinstance(expected, dict) and expected
    if kind == 'day-catalog':
        assert not expected['can_manage'] and not expected['can_publish']
        assert set(expected) == {'can_manage', 'can_publish', 'scenes', 'defaults', 'message'}
        assert (await employee.get('/api/v1/attendance/settings/day-policies')).status_code == 403
    else:
        assert (await employee.get('/api/v1/attendance/settings/outing-rules')).status_code == 403
    reader = await login_reader(s, ['attendance:read'])
    response = await reader.get(path)
    assert response.status_code == 200 and response.json() == expected
    denied = await login_reader(s, ['employee:read'])
    assert (await denied.get(path)).status_code == 403
    assert await day_period_state(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['week', 'period'])
async def test_enabled_schedule_warning_reads_only_authorized_existing_employee(schedule_named_writer, kind):
    s = schedule_named_writer
    path, body, status = await schedule_version_command(s, kind + '_action')
    enabled = await post_ok(s.admin, path, body, status)
    assert enabled['state'] == 'enabled'
    path = '/api/v1/attendance/schedule/' + ('weekly-warnings' if kind == 'week' else 'period-warnings')
    params = dict(employee_id=s.nv_employee, start_date=str(VERSION_DAY), end_date=str(VERSION_DAY))
    before = await named_version_state(s)
    try:
        company = await login_reader(s, ['attendance:read'])
        response = await company.get(path, params=params)
        assert response.status_code == 200
        expected = response.json()
        assert expected['items'] and {row['employee_id'] for row in expected['items']} == {s.nv_employee}
        limited = await login_reader(s, ['attendance:read'], 'self')
        assert (await limited.get(path, params=params)).status_code == 404
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.nv_employee))).status_code == 200
        own, response = await s.login()
        assert response.status_code == 200
        response = await own.get(path, params=params)
        assert response.status_code == 200 and response.json() == expected
        denied = await login_reader(s, ['portal:access'])
        assert (await denied.get(path, params=params)).status_code == 403
        assert await named_version_state(s) == before
    finally:
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.eid))).status_code == 200
