"""六个管理入口的真实本人操作，以及本人分配角色的晚INSERT等待。"""
import asyncio
from copy import deepcopy
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.core.security import verify_password
from app.models.hr import LifecycleEvent
from app.models.system import Employee, Role, User, UserRole
from tests.rbac_client import assignment_body, grant_role, patch_user, role_body, user_body
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_rbac_waiting_session_boundaries import (
    allow_updated_time, assert_same_source, source_state,
)
from tests.test_training_write_access import wait_for_holder

NORMAL_ACTIONS = ['create_role', 'update_role', 'grant_role', 'create_user', 'match_accounts',
                  'user_display', 'user_reset', 'user_status', 'user_bind', 'user_clear', 'user_roles']


@pytest_asyncio.fixture
async def rbac_self_writer(accounts):
    s = accounts
    s.rbac_prefix = 'rw_' + uuid4().hex[:12]
    s.rbac_people = []
    async with s.factory() as db:
        existing_users = set(await db.scalars(select(User.id)))
    admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    s.rbac_admin = admin
    try:
        assert (await grant_role(admin, s.rid, {'permission_codes': ['system:rbac']})).status_code == 200
        for index in range(2):
            response = await admin.post('/api/v1/hr/employees', json=dict(
                employee_no=f'{s.rbac_prefix}_{index}', name='账号检查隔离员工', hire_date='2026-11-01'))
            assert response.status_code == 201
            s.rbac_people.append(response.json()['id'])
        assert (await patch_user(admin, s.uid, {'employee_id': s.rbac_people[0]})).status_code == 200
        response = await admin.post('/api/v1/rbac/roles', json=dict(code=s.rbac_prefix + '_other',
            name='可合法分配的普通角色', permission_codes=['employee:read'], data_scope_type='self'))
        assert response.status_code == 201
        s.rbac_other_role = response.json()['id']
        s.rbac_worker, response = await s.login()
        assert response.status_code == 200
        s.rbac_sid = s.rbac_worker.cookies.get('session_id')
        assert s.rbac_sid and await s.redis.exists('session:' + s.rbac_sid)
        s.rbac_probe = s.client()
        s.rbac_probe.cookies.set('session_id', s.rbac_sid)
        yield s
    finally:
        assert (await patch_user(admin, s.uid, {'clear_employee': True})).status_code == 200
        async with s.factory() as db:
            added_users = set(await db.scalars(select(User.id))) - existing_users
            own_roles = select(Role.id).where(Role.code.startswith(s.rbac_prefix))
            await db.execute(delete(UserRole).where(UserRole.role_id.in_(own_roles)))
            await db.execute(delete(UserRole).where(UserRole.user_id.in_(added_users)))
            await db.execute(delete(User).where(User.id.in_(added_users)))
            from app.models.system import RolePermission
            await db.execute(delete(RolePermission).where(RolePermission.role_id.in_(own_roles)))
            await db.execute(delete(Role).where(Role.code.startswith(s.rbac_prefix)))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(s.rbac_people)))
            await db.execute(delete(Employee).where(Employee.id.in_(s.rbac_people)))
            await db.commit()


async def self_request(s, action):
    worker = s.rbac_worker
    if action == 'create_role':
        return 'POST', '/api/v1/rbac/roles', dict(code=s.rbac_prefix + '_new',
            name='本人正常新建角色', permission_codes=[], data_scope_type='self'), 201
    if action == 'update_role':
        return 'PATCH', f'/api/v1/rbac/roles/{s.rid}', await role_body(worker, s.rid, {'name': '本人合法修改所属角色'}), 200
    if action == 'grant_role':
        return 'POST', f'/api/v1/rbac/roles/{s.rid}/permissions', await role_body(worker, s.rid,
            {'permission_codes': ['system:rbac', 'employee:read']}), 200
    if action == 'create_user':
        return 'POST', '/api/v1/rbac/users', await assignment_body(worker, dict(username=s.rbac_prefix + '_new',
            password=s.new, display_name='本人正常新建账号', employee_id=s.rbac_people[1], role_ids=[s.rid])), 201
    if action == 'match_accounts':
        return 'POST', '/api/v1/rbac/users/match-employees', await assignment_body(worker,
            dict(password=s.new, role_ids=[s.rid])), 200
    changes = {
        'user_display': {'display_name': '本人合法修改显示名称'},
        'user_reset': {'reset_password': s.new}, 'user_status': {'status': 'disabled'},
        'user_bind': {'employee_id': s.rbac_people[1]}, 'user_clear': {'clear_employee': True},
        'user_roles': {'role_ids': [s.rbac_other_role]},
    }[action]
    return 'PATCH', f'/api/v1/rbac/users/{s.uid}', await user_body(worker, s.uid, changes), 200


def allow_own_user_change(s, action, before, after, expected):
    row = expected['app_user'][s.uid]
    actual = after['app_user'][s.uid]
    if action == 'user_display':
        row['display_name'] = '本人合法修改显示名称'
    if action == 'user_reset':
        valid_password = verify_password(actual['password_hash'], s.new)
        assert valid_password, '新口令必须通过真实密码校验'
        row.update(password_hash=actual['password_hash'], must_change_password=True,
                   failed_attempts=0, locked_until=None)
    if action == 'user_status':
        row['status'] = 'disabled'
    if action == 'user_bind':
        row['employee_id'] = s.rbac_people[1]
    if action == 'user_clear':
        row['employee_id'] = None
    if action != 'user_display':
        row['session_version'] += 1
    allow_updated_time(row, actual)


def allow_role_assignments(expected, after, user_id, chosen):
    old_links = expected['user_role']
    for key in [key for key, row in old_links.items() if row['user_id'] == user_id]:
        del old_links[key]
    actual = {key: row for key, row in after['user_role'].items() if row['user_id'] == user_id}
    correct = (len(actual) == len(chosen) and {row['role_id'] for row in actual.values()} == set(chosen)
               and all(set(row) == {'id', 'user_id', 'role_id'} for row in actual.values()))
    assert correct, '账号只应关联本次明确选择的角色'
    old_links.update(deepcopy(actual))


def allow_new_users(s, action, body, before, after, expected, people):
    new_users = {key: row for key, row in after['app_user'].items() if key not in before['app_user']}
    if action == 'create_user':
        wanted = {s.rbac_people[1]: (body['username'], body['display_name'])}
    else:
        linked = {row['employee_id'] for row in before['app_user'].values() if row['employee_id'] is not None}
        usernames = {row['username'] for row in before['app_user'].values()}
        wanted = {row['id']: (row['employee_no'], row['name']) for row in people.values()
                  if row['status'] != 'left' and row['id'] not in linked and row['employee_no'] not in usernames}
    assert len(new_users) == len(wanted) and wanted
    for key, row in new_users.items():
        identity = wanted.pop(row['employee_id'], None)
        valid = (identity == (row['username'], row['display_name']) and row['status'] == 'active'
                 and row['must_change_password'] is True and row['session_version'] == 0
                 and row['failed_attempts'] == 0 and row['locked_until'] is None and row['last_login_at'] is None
                 and verify_password(row['password_hash'], s.new))
        assert valid, '新账号、初始口令和员工关联必须符合所填内容'
        expected['app_user'][key] = deepcopy(row)
        allow_role_assignments(expected, after, key, [s.rid])
    assert not wanted


async def assert_normal_change(s, action, body, response, before, after, people):
    expected = deepcopy(before)
    invalidates = action in ('update_role', 'grant_role', 'user_reset', 'user_status', 'user_bind', 'user_clear', 'user_roles')
    if action == 'create_role':
        row = after['role'][response.json()['id']]
        valid = (row['code'] == body['code'] and row['name'] == body['name']
                 and row['data_scope_type'] == 'self' and row['status'] == 'active'
                 and row['is_super'] is False and row['field_visibility'] == {} and row['description'] is None)
        assert valid, '新角色应按本次填写内容建立'
        expected['role'][row['id']] = deepcopy(row)
    elif action == 'update_role':
        role = expected['role'][s.rid]
        role['name'] = body['name']
        allow_updated_time(role, after['role'][s.rid])
        allow_own_user_change(s, action, before, after, expected)
    elif action == 'grant_role':
        for key in [key for key, row in expected['role_permission'].items() if row['role_id'] == s.rid]:
            del expected['role_permission'][key]
        links = {key: row for key, row in after['role_permission'].items() if row['role_id'] == s.rid}
        permission_codes = {before['permission'][row['permission_id']]['code'] for row in links.values()}
        assert len(links) == 2 and permission_codes == {'system:rbac', 'employee:read'}
        expected['role_permission'].update(deepcopy(links))
        allow_own_user_change(s, action, before, after, expected)
    elif action in ('create_user', 'match_accounts'):
        allow_new_users(s, action, body, before, after, expected, people)
    else:
        allow_own_user_change(s, action, before, after, expected)
        if action == 'user_roles':
            allow_role_assignments(expected, after, s.uid, [s.rbac_other_role])
    assert_same_source(after, expected)
    assert (await s.rbac_probe.get('/api/v1/auth/me')).status_code == (401 if invalidates else 200)
    assert bool(await s.redis.exists('session:' + s.rbac_sid)) is not invalidates


@pytest.mark.asyncio
@pytest.mark.parametrize('action', NORMAL_ACTIONS)
async def test_rbac_six_entries_allow_real_current_actor_operations(rbac_self_writer, action):
    s = rbac_self_writer
    method, path, body, status = await self_request(s, action)
    before = await source_state(s)
    async with s.factory() as db:
        people = {row['id']: dict(row) for row in (await db.execute(select(Employee.__table__))).mappings()}
    response = await s.rbac_worker.request(method, path, json=body)
    after = await source_state(s)
    print('RBAC_SELF_WRITE ' + json.dumps({'action': action, 'actual_status': response.status_code,
        'expected_status': status, 'real_login': True, 'business_changed': before != after}, sort_keys=True))
    assert response.status_code == status
    await assert_normal_change(s, action, body, response, before, after, people)


async def observed_user_role_insert_wait(s, holder_pid, pending):
    await wait_for_holder(s, holder_pid, pending)
    async with s.factory() as db:
        rows = (await db.execute(text("SELECT query FROM pg_stat_activity WHERE datname=current_database() "
            "AND wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))"), {'holder': holder_pid})).scalars().all()
    assert len(rows) == 1 and 'insert into user_role' in rows[0].lower(), '必须实际等待本人角色关联INSERT'
    assert not pending.done()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'logout'])
async def test_rbac_self_assignment_rechecks_after_late_user_role_insert(rbac_self_writer, change):
    s = rbac_self_writer
    method, path, body, _ = await self_request(s, 'user_roles')
    before = await source_state(s)
    pending = None
    async with s.factory() as holder:
        await holder.execute(select(Role.id).where(Role.id == s.rbac_other_role).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.rbac_worker.request(method, path, json=body))
        try:
            await observed_user_role_insert_wait(s, holder_pid, pending)
            if change == 'logout':
                response = await s.rbac_worker.post('/api/v1/auth/logout')
                assert response.status_code == 200
                assert not await s.redis.exists('session:' + s.rbac_sid)
                assert (await s.rbac_probe.get('/api/v1/auth/me')).status_code == 401
                assert_same_source(await source_state(s), before)
                await observed_user_role_insert_wait(s, holder_pid, pending)
        finally:
            await holder.rollback()
            response = await asyncio.wait_for(pending, 30)
    after = await source_state(s)
    print('RBAC_LATE_SELF_ASSIGNMENT ' + json.dumps({'change': change,
        'stage': 'user_role_foreign_key_insert', 'actual_insert_wait': True,
        'old_cookie_invalidated_before_release': change == 'logout',
        'actual_status': response.status_code, 'business_unchanged': after == before}, sort_keys=True))
    assert response.status_code == (200 if change == 'none' else 401)
    if change == 'none':
        await assert_normal_change(s, 'user_roles', body, response, before, after, {})
    else:
        assert_same_source(after, before)


async def observed_actor_row_wait(s, holder_pid, pending):
    await wait_for_holder(s, holder_pid, pending)
    async with s.factory() as db:
        rows = (await db.execute(text("SELECT query FROM pg_stat_activity WHERE datname=current_database() "
            "AND wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))"), {'holder': holder_pid})).scalars().all()
    assert len(rows) == 1 and 'app_user' in rows[0].lower() and 'for update' in rows[0].lower()
    assert not pending.done()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'logout'])
async def test_rbac_reads_redis_after_waiting_for_current_actor_row(rbac_self_writer, change):
    """候选新增保护的正反对照；旧镜像没有这个User锁，不能拿来冒充旧版等待基线。"""
    s = rbac_self_writer
    method, path, body, _ = await self_request(s, 'create_role')
    before = await source_state(s)
    async with s.factory() as holder:
        await holder.execute(select(User.id).where(User.id == s.uid).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.rbac_worker.request(method, path, json=body))
        try:
            await observed_actor_row_wait(s, holder_pid, pending)
            if change == 'logout':
                assert (await s.rbac_worker.post('/api/v1/auth/logout')).status_code == 200
                assert not await s.redis.exists('session:' + s.rbac_sid)
                assert (await s.rbac_probe.get('/api/v1/auth/me')).status_code == 401
                assert_same_source(await source_state(s), before)
                await observed_actor_row_wait(s, holder_pid, pending)
        finally:
            await holder.rollback()
            response = await asyncio.wait_for(pending, 30)
    after = await source_state(s)
    print('RBAC_ACTOR_ROW_SESSION ' + json.dumps({'change': change, 'actual_actor_row_wait': True,
        'old_cookie_invalidated_before_release': change == 'logout',
        'actual_status': response.status_code, 'business_unchanged': after == before}, sort_keys=True))
    assert response.status_code == (201 if change == 'none' else 401)
    if change == 'none':
        await assert_normal_change(s, 'create_role', body, response, before, after, {})
    else:
        assert_same_source(after, before)
