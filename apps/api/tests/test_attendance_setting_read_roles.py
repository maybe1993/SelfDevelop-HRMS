"""考勤设置查询：整条人员范围与共享目录分开核对，不改原设置断言。"""
import pytest

from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_last_thirteen_settings_waiting_access import (
    FAMILIES, last_settings_writer, last_role, last_state,
)
from tests.test_remaining_attendance_settings_waiting_access import (
    remaining_settings_writer, remaining_settings_state,
)
from tests.rbac_client import patch_role


@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['punch', 'alert', 'makeup', 'period', 'compliance',
    'comprehensive', 'outing', 'exempt'])
async def test_existing_settings_read_normal_function_and_person_scope(last_settings_writer, family):
    s = last_settings_writer
    path = '/api/v1/attendance/settings/' + FAMILIES[family][1]
    ids = {identifier for name, identifier in s.ls_ids.items() if name in [family, family + '_foreign']}
    before = await last_state(s)
    company = await last_role(s, ['attendance:read'])
    response = await company.get(path)
    assert response.status_code == 200
    expected = {row['id']: row for row in response.json() if row['id'] in ids}
    assert set(expected) == ids
    for scope in ['self', 'dept']:
        reader = await last_role(s, ['attendance:read'], scope)
        response = await reader.get(path)
        assert response.status_code == 200
        actual = {row['id']: row for row in response.json() if row['id'] in ids}
        if family in ['punch', 'alert']:
            allowed = ids  # 模块共享目录，不包含逐人实际考勤资料。
        elif family == 'exempt' or scope == 'dept':
            allowed = {s.ls_ids[family]}
        else:
            allowed = set()  # 主配置绑定同部门另一员工/整个部门，不能当作本人配置。
        assert actual == {key: expected[key] for key in allowed}
    denied = await last_role(s, ['portal:access'])
    assert (await denied.get(path)).status_code == 403
    assert await last_state(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['calendar', 'group', 'exempt', 'selector', 'specialist'])
async def test_remaining_settings_options_read_normal_and_limited_scope(remaining_settings_writer, kind):
    s = remaining_settings_writer
    segment = {'calendar': 'calendars', 'group': 'groups', 'exempt': 'exempts',
               'selector': 'selector-options', 'specialist': 'specialist-candidates'}[kind]
    path = '/api/v1/attendance/settings/' + segment
    before = await remaining_settings_state(s)

    async def reader(scope, permissions):
        changed = await patch_role(s.admin, s.rid, dict(data_scope_type=scope, permission_codes=permissions))
        assert changed.status_code == 200
        client, response = await s.login()
        assert response.status_code == 200 and client.cookies.get('session_id')
        return client

    company = await reader('company', ['attendance:read'])
    response = await company.get(path)
    assert response.status_code == 200
    full = response.json()
    if kind == 'selector':
        assert set(s.rs_departments).issubset({row['id'] for row in full['departments']})
    elif kind == 'specialist':
        assert {s.uid, s.aid}.issubset({row['user_id'] for row in full})
    else:
        ids = {'calendar': set(s.rs_calendars), 'group': {s.rs_group}, 'exempt': set(s.rs_exemptions)}[kind]
        expected = {row['id']: row for row in full if row['id'] in ids}
        assert set(expected) == ids

    limited = await reader('self', ['attendance:read'])
    response = await limited.get(path)
    assert response.status_code == 200
    actual = response.json()
    if kind == 'selector':
        assert actual == {'departments': [], 'positions': []}
    elif kind == 'specialist':
        assert {row['user_id'] for row in actual} == {s.uid}
        assert all(set(row) == {'user_id', 'name'} for row in actual)
    else:
        allowed = {'calendar': set(s.rs_calendars), 'group': {s.rs_group}, 'exempt': {s.rs_exemptions[0]}}[kind]
        assert {row['id']: row for row in actual if row['id'] in ids} == {key: expected[key] for key in allowed}
    denied = await reader('company', ['portal:access'])
    assert (await denied.get(path)).status_code == 403
    assert await remaining_settings_state(s) == before
