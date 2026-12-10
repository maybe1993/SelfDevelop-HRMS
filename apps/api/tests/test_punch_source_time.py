"""打卡来源时间设置用真实角色、独立登录和隔离库核对。"""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Department, Employee
from app.services import punch_source_time
from app.services.attendance_freshness import lock_sources
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_training_write_access import wait_for_holder


ROOT = '/api/v1/attendance/import/source-time-settings'


def versions(source):
    return f'{ROOT}/{source}/versions'


def change(mode, expected=None):
    return dict(time_mode=mode, expected_version_id=expected)


@pytest_asyncio.fixture
async def source_settings(accounts, monkeypatch):
    s = accounts
    tag = uuid4().hex[:12]
    s.device, s.manual = f'device-{tag}', f'manual-{tag}'
    monkeypatch.setattr(punch_source_time, 'get_settings', lambda: SimpleNamespace(
        ATTENDANCE_IMPORT_CLIENT_KEYS={s.device: {'test-key-id': 'synthetic-not-sent'}},
    ))
    s.a, login = await s.login(is_admin=True)
    assert login.status_code == 200
    s.b, login = await s.login(is_admin=True)
    assert login.status_code == 200
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchSourceTimeVersion).where(
                PunchSourceTimeVersion.created_by_user_id.in_([s.uid, s.aid]),
            ))


async def history(client, source):
    response = await client.get(versions(source))
    assert response.status_code == 200, response.text
    return response.json()['items']


async def stored(s, source):
    async with s.factory() as db:
        rows = (await db.scalars(punch_source_time.source_versions(source))).all()
        return [(row.id, row.time_mode, row.created_by_user_id) for row in rows]


@pytest.mark.asyncio
async def test_real_company_importer_registers_manual_source_and_reads_existing_signed_source(source_settings):
    s = source_settings
    importer = await role_login(s, ['attendance:import'], {})
    original = await importer.get(ROOT)
    assert original.status_code == 200 and original.json()['can_manage'] is True
    original_rows = {row['source_system']: row for row in original.json()['items']}
    assert original_rows[s.device]['time_mode'] is None and original_rows[s.device]['current_version_id'] is None
    assert original_rows[s.device]['browser_import_allowed'] is False
    assert original_rows['browser_csv']['browser_import_allowed'] is True
    assert 'browser_csv' in original_rows and s.manual not in original_rows
    assert 'test-key-id' not in original.text and 'synthetic-not-sent' not in original.text
    assert (await s.b.get(versions(s.manual))).status_code == 404

    first = await importer.post(versions(s.manual), json=change('employee_local'))
    signed = await importer.post(versions(s.device), json=change('explicit_offset'))
    assert first.status_code == signed.status_code == 201, (first.text, signed.text)
    first_row, signed_row = first.json(), signed.json()
    second = await importer.post(versions(s.manual), json=change('beijing', first_row['id']))
    assert second.status_code == 201, second.text
    second_row = second.json()

    assert await history(s.b, s.manual) == [second_row, first_row]
    assert await history(s.b, s.device) == [signed_row]
    assert await stored(s, s.manual) == [(second_row['id'], 'beijing', s.uid), (first_row['id'], 'employee_local', s.uid)]
    rows = {row['source_system']: row for row in (await s.b.get(ROOT)).json()['items']}
    assert rows[s.manual] == dict(source_system=s.manual, current_version_id=second_row['id'],
                                 time_mode='beijing', browser_import_allowed=True, updated_at=second_row['created_at'])
    assert rows[s.device]['time_mode'] == 'explicit_offset'


@pytest.mark.asyncio
async def test_scope_and_reserved_source_cannot_change_values(source_settings):
    s = source_settings
    current = await s.a.post(versions(s.device), json=change('explicit_offset'))
    assert current.status_code == 201, current.text
    before = await history(s.b, s.device)
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'self'})).status_code == 200
    scoped = await role_login(s, ['attendance:import'], {})
    options = await scoped.get(ROOT)
    assert options.status_code == 200 and options.json()['can_manage'] is False
    assert [row['source_system'] for row in options.json()['items']] == ['browser_csv']
    assert (await scoped.get(versions(s.device))).status_code == 403
    assert (await scoped.post(versions(s.device), json=change('beijing', current.json()['id']))).status_code == 403
    readonly = await role_login(s, ['attendance:read'], {})
    assert (await readonly.get(ROOT)).status_code == 403
    assert (await readonly.post(versions(s.device), json=change('beijing', current.json()['id']))).status_code == 403

    for forbidden_source in ('makeup_approval', 'MAKEUP_APPROVAL', 'invalid source'):
        rejected = await s.a.post(versions(forbidden_source), json=change('beijing'))
        assert rejected.status_code == 422 and rejected.json()['code'] == 'SOURCE_TIME_INVALID_SOURCE'
    assert (await s.a.post(versions(s.device), json=change('host_clock', current.json()['id']))).status_code == 422
    assert await history(s.b, s.device) == before
    assert await stored(s, s.device) == [(current.json()['id'], 'explicit_offset', s.aid)]


@pytest.mark.asyncio
async def test_source_time_history_requires_company_import_role(source_settings):
    s = source_settings
    first = await s.a.post(versions(s.manual), json=change('employee_local'))
    assert first.status_code == 201, first.text
    latest = await s.a.post(versions(s.manual), json=change('beijing', first.json()['id']))
    assert latest.status_code == 201, latest.text
    expected = [latest.json(), first.json()]

    company = await role_login(s, ['attendance:import'], {})
    assert await history(company, s.manual) == expected

    async with s.factory.begin() as db:
        department = Department(code=s.manual, name='打卡来源时间测试部门')
        db.add(department)
        await db.flush()
        employee = Employee(employee_no=s.manual, name='打卡来源时间测试员工',
                            status='active', department_id=department.id)
        db.add(employee)
        await db.flush()
        department_id, employee_id = department.id, employee.id

    try:
        assert (await patch_user(s.a, s.uid, {'employee_id': employee_id})).status_code == 200
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
        scoped = await role_login(s, ['attendance:import'], {})
        me = (await scoped.get('/api/v1/auth/me')).json()
        assert me['employee_id'] == employee_id and me['data_scope_unrestricted'] is False
        assert me['permissions'] == ['attendance:import']
        options = await scoped.get(ROOT)
        assert options.status_code == 200 and options.json()['can_manage'] is False
        assert [row['source_system'] for row in options.json()['items']] == ['browser_csv']
        assert (await scoped.get(versions(s.manual))).status_code == 403

        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
        reader = await role_login(s, ['attendance:read'], {})
        me = (await reader.get('/api/v1/auth/me')).json()
        assert me['data_scope_unrestricted'] is True and me['permissions'] == ['attendance:read']
        assert (await reader.get(ROOT)).status_code == 403
        assert (await reader.get(versions(s.manual))).status_code == 403

        reviewer = await role_login(s, ['attendance:import'], {})
        assert reviewer.cookies.get('session_id') != company.cookies.get('session_id')
        assert reviewer.cookies.get('session_id') != reader.cookies.get('session_id')
        assert await history(reviewer, s.manual) == expected
        assert await stored(s, s.manual) == [
            (latest.json()['id'], 'beijing', s.aid),
            (first.json()['id'], 'employee_local', s.aid),
        ]
    finally:
        assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200
        async with s.factory.begin() as db:
            await db.execute(delete(Employee).where(Employee.id == employee_id))
            await db.execute(delete(Department).where(Department.id == department_id))


@pytest.mark.asyncio
async def test_two_stale_source_forms_preserve_one_new_version(source_settings):
    s = source_settings
    start = await s.a.post(versions(s.manual), json=change('employee_local'))
    assert start.status_code == 201, start.text
    first = start.json()
    user_a = await role_login(s, ['attendance:import'], {})
    user_b, login = await s.login()
    assert login.status_code == 200
    responses = await asyncio.gather(
        user_a.post(versions(s.manual), json=change('beijing', first['id'])),
        user_b.post(versions(s.manual), json=change('explicit_offset', first['id'])),
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    winner = next(response.json() for response in responses if response.status_code == 201)
    conflict = next(response.json() for response in responses if response.status_code == 409)
    assert conflict['code'] == 'SOURCE_TIME_VERSION_CHANGED'
    assert await history(s.b, s.manual) == [winner, first]
    assert await stored(s, s.manual) == [(winner['id'], winner['time_mode'], s.uid), (first['id'], 'employee_local', s.aid)]


@pytest.mark.asyncio
async def test_time_setting_rechecks_current_permission_after_import_lock_wait(source_settings):
    s = source_settings
    importer = await role_login(s, ['attendance:import'], {})
    initial = await s.a.post(versions(s.device), json=change('beijing'))
    assert initial.status_code == 201, initial.text
    holder = s.factory()
    await holder.begin()
    pending = None
    try:
        await lock_sources(holder)
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(importer.post(versions(s.device), json=change('employee_local', initial.json()['id'])))
        await wait_for_holder(s, pid, pending)
        changed = await patch_role(s.a, s.rid, {'data_scope_type': 'self'})
        assert changed.status_code == 200, changed.text
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            refused = await asyncio.wait_for(pending, 20)
    assert refused.status_code == 401
    assert await history(s.b, s.device) == [initial.json()]
    assert await stored(s, s.device) == [(initial.json()['id'], 'beijing', s.aid)]
