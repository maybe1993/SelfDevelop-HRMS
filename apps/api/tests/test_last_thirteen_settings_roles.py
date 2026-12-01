"""余13入口的角色与保存前撤权检查；不冒充数据库在途等待。"""
import json
from copy import deepcopy

import pytest

from tests.test_hs02_sessions import accounts
from tests.rbac_client import patch_role
from tests.test_last_thirteen_settings_waiting_access import (
    OPERATIONS, SCOPED, NO_DATABASE_WAIT, last_settings_writer, last_role,
    last_operation, last_request, last_state, last_normal_effect,
)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize('role', ['writer', 'read_only', 'no_feature'])
async def test_last_thirteen_complete_role_feature_matrix(last_settings_writer, operation, role):
    s = last_settings_writer
    permissions = {'writer': ['attendance:read', 'attendance:write'],
        'read_only': ['attendance:read'], 'no_feature': []}[role]
    client = s.worker if role == 'writer' else await last_role(s, permissions)
    _, _, _, _, _, listing_path, normal_status = last_operation(s, operation)
    listing = await client.get(listing_path)
    assert listing.status_code == (403 if role == 'no_feature' else 200)
    before = await last_state(s)
    response = await last_request(s, client, operation)
    after = await last_state(s)
    print(json.dumps(dict(proof='LAST_SETTINGS_ROLE_MATRIX', operation=operation, role=role,
        read_status=listing.status_code, status=response.status_code,
        original_records_unchanged=after == before, database_wait_observed=False)))
    assert response.status_code == (normal_status if role == 'writer' else 403)
    if role == 'writer':
        last_normal_effect(s, operation, response, before, after)
    else:
        assert after == before


async def scope_refusal(s, client, method, path, payload, before):
    response = await client.request(method, path, json=payload)
    assert response.status_code == 404
    assert await last_state(s) == before
    return response


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', SCOPED)
async def test_last_ten_scoped_settings_allow_own_and_refuse_foreign_or_mixed_whole_record(last_settings_writer, operation):
    s = last_settings_writer
    client = await last_role(s, ['attendance:read', 'attendance:write'], 'dept')
    _, _, method, own_path, own_payload, listing_path, normal_status = last_operation(s, operation)
    family = operation.split('_', 1)[1]
    listing = await client.get(listing_path)
    assert listing.status_code == 200
    visible = {row['id'] for row in listing.json()}
    assert s.ls_ids[family] in visible
    if family + '_foreign' in s.ls_ids:
        assert s.ls_ids[family + '_foreign'] not in visible
    before = await last_state(s)
    allowed = await last_request(s, client, operation)
    assert allowed.status_code == normal_status
    after_allowed = await last_state(s)
    last_normal_effect(s, operation, allowed, before, after_allowed)

    _, _, foreign_method, foreign_path, foreign_payload, _, _ = last_operation(s, operation, foreign=True)
    # 更新/启用另测外部原记录；新建用独立新名称，避免重复名称掩盖范围判断。
    foreign = await scope_refusal(s, client, foreign_method, foreign_path, foreign_payload, after_allowed)
    if operation.startswith('update_'):
        mixed = deepcopy(own_payload)
        mixed['scope_values'] = [s.ls_people[1], s.ls_people[2]]
        await scope_refusal(s, client, method, own_path, mixed, after_allowed)
    elif operation.startswith('create_') and family != 'exempt':
        mixed = deepcopy(foreign_payload)
        if family == 'period':
            mixed['scope_values'] = list(s.ls_departments)
            mixed['exclude_employee_ids'] = [s.ls_people[0], s.ls_people[2]]
        else:
            mixed['scope_values'] = [s.ls_people[1], s.ls_people[2]]
        await scope_refusal(s, client, foreign_method, foreign_path, mixed, after_allowed)
    if not operation.startswith('create_'):
        unknown_path = listing_path + '/2147483647' + ('/enable' if operation.startswith('enable_') else '')
        unknown = await scope_refusal(s, client, method, unknown_path, own_payload, after_allowed)
        assert foreign.json()['message'] == unknown.json()['message']
    print(json.dumps(dict(proof='LAST_SETTINGS_CURRENT_SCOPE_MATRIX', operation=operation,
        allowed_status=allowed.status_code, foreign_status=foreign.status_code,
        whole_record_preserved=True, database_wait_observed=False)))


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', NO_DATABASE_WAIT)
async def test_client_prepared_before_http_save_then_revoked_is_not_an_inflight_wait(last_settings_writer, operation):
    s = last_settings_writer
    _, _, method, path, payload, listing_path, _ = last_operation(s, operation)
    opened = await s.worker.get(listing_path)
    assert opened.status_code == 200
    # 到这里仅客户端准备好资料，尚未发起保存HTTP请求，没有暂停服务或模拟SQL等待。
    prepared = deepcopy(payload)
    before = await last_state(s)
    changed = await patch_role(s.admin, s.rid, {'permission_codes': ['attendance:read']})
    assert changed.status_code == 200
    old = await s.worker.request(method, path, json=prepared)
    if operation == 'create_alert' and old.status_code == 201:
        s.ls_extra_alert_ids.add(old.json()['id'])
    after_old = await last_state(s)
    reader, login = await s.login()
    assert login.status_code == 200 and reader.cookies.get('session_id')
    readback = await reader.get(listing_path)
    assert readback.status_code == 200
    fresh = await reader.request(method, path, json=prepared)
    if operation == 'create_alert' and fresh.status_code == 201:
        s.ls_extra_alert_ids.add(fresh.json()['id'])
    after_fresh = await last_state(s)
    print(json.dumps(dict(proof='LAST_SETTINGS_CLIENT_PRE_SAVE_REVOKE', operation=operation,
        phase='client_prepared_before_http_save', old_cookie_status=old.status_code,
        fresh_reader_status=fresh.status_code, original_records_unchanged=after_old == after_fresh == before,
        database_wait_observed=False, inflight_protection_verified=False)))
    assert old.status_code == 401
    assert fresh.status_code == 403
    assert after_old == after_fresh == before
