"""真实角色行/全局维护闸等待后，正常保存与旧登录失效分别核对。"""
import asyncio
import copy
import json
import re

import pytest
from sqlalchemy import select, text

from app.core.security import verify_password
from app.models.system import DataScopeRule, Permission, Role, RolePermission, User, UserRole
from tests.rbac_client import grant_role, role_body
from tests.test_hs02_sessions import accounts


MODELS = (Role, Permission, RolePermission, DataScopeRule, UserRole, User)


async def source_state(s):
    """只在内存核对全字段，禁止把口令摘要或登录凭据写入公开证据。"""
    async with s.factory() as db:
        return {
            model.__tablename__: {
                row['id']: dict(row)
                for row in (await db.execute(select(model.__table__).order_by(model.id))).mappings()
            }
            for model in MODELS
        }


def assert_same_source(actual, expected):
    # 单独布尔值避免pytest失败展开资料中的口令摘要。
    unchanged = actual == expected
    assert unchanged, '角色、权限、范围、分配或账号资料发生了未授权变化'


def allow_updated_time(expected_row, actual_row):
    valid_time = actual_row['updated_at'] >= expected_row['updated_at']
    assert valid_time, '更新时间不得倒退'
    expected_row['updated_at'] = actual_row['updated_at']


def assert_password_change_only(s, before, after):
    expected = copy.deepcopy(before)
    user = expected[User.__tablename__][s.uid]
    changed = after[User.__tablename__][s.uid]
    password_changed = (changed['password_hash'] != user['password_hash']
                        and verify_password(changed['password_hash'], s.new))
    assert password_changed, '必须由正常改密保存新口令'
    user['password_hash'] = changed['password_hash']
    user['session_version'] += 1
    user['must_change_password'] = False
    allow_updated_time(user, changed)
    assert_same_source(after, expected)


def assert_normal_role_change_only(s, before, after, name):
    expected = copy.deepcopy(before)
    role = expected[Role.__tablename__][s.rid]
    role['name'] = name
    allow_updated_time(role, after[Role.__tablename__][s.rid])
    # 合法修改本人角色会按现有规则使本人旧登录失效，不能据此拒绝本次保存。
    user = expected[User.__tablename__][s.uid]
    user['session_version'] += 1
    allow_updated_time(user, after[User.__tablename__][s.uid])
    assert_same_source(after, expected)


async def observed_request_wait(s, holder_pid, pending, boundary, requester_pid=None):
    """须由指定独立连接实际阻塞，并核对等待的SQL，不能用时间延迟充当证据。"""
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text(
                "SELECT pid, wait_event, query FROM pg_stat_activity "
                "WHERE datname=current_database() AND wait_event_type='Lock' "
                "AND :holder=ANY(pg_blocking_pids(pid))"
            ), {'holder': holder_pid})).mappings().all()
        for row in rows:
            query = row['query'].lower()
            matches = (row['wait_event'] == 'advisory' and 'pg_advisory_xact_lock' in query
                       if boundary == 'global_gate'
                       else bool(re.search(r'\bfrom\s+"?role"?\b', query))
                            and 'for update' in query and row['wait_event'] != 'advisory')
            if matches and (requester_pid is None or row['pid'] == requester_pid):
                assert not pending.done(), '请求已结束，不能当作等待中失效检查'
                return row['pid']
        if pending.done():
            raise AssertionError('请求未等到指定角色记录或全局维护闸')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到指定连接实际阻塞请求，不能作为在途等待证据')


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary,change', [
    pytest.param('role_row', 'none', id='role-row-normal'),
    pytest.param('role_row', 'password', id='role-row-password-change'),
    pytest.param('global_gate', 'none', id='global-gate-normal'),
    pytest.param('global_gate', 'logout', id='global-gate-logout'),
])
async def test_role_write_uses_valid_session_after_real_wait(accounts, boundary, change):
    s = accounts
    admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    response = await grant_role(admin, s.rid, {'permission_codes': ['system:rbac']})
    assert response.status_code == 200
    worker, response = await s.login()
    assert response.status_code == 200
    sid = worker.cookies.get('session_id')
    assert sid and await s.redis.exists('session:' + sid)
    # 在取锁前读真实表单凭据，避免把读表单等待误当成保存等待。
    name = '等待检查后的合法角色名称'
    body = await role_body(worker, s.rid, {'name': name})
    before = await source_state(s)
    expected = before
    probe = s.client()
    probe.cookies.set('session_id', sid)
    assert (await probe.get('/api/v1/auth/me')).status_code == 200
    invalidated = False

    async with s.factory() as holder:
        await holder.begin()
        if boundary == 'role_row':
            await holder.execute(select(Role.id).where(Role.id == s.rid).with_for_update())
        else:
            await holder.execute(text('SELECT pg_advisory_xact_lock(1796040601)'))
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(worker.patch(f'/api/v1/rbac/roles/{s.rid}', json=body))
        try:
            requester_pid = await observed_request_wait(s, holder_pid, pending, boundary)
            if change == 'password':
                changed = await asyncio.wait_for(worker.post('/api/v1/auth/change-password', json={
                    'old_password': s.password, 'new_password': s.new,
                }), 15)
                assert changed.status_code == 200
                expected = await source_state(s)
                assert_password_change_only(s, before, expected)
            elif change == 'logout':
                changed = await asyncio.wait_for(worker.post('/api/v1/auth/logout'), 15)
                assert changed.status_code == 200
                expected = await source_state(s)
                assert_same_source(expected, before)
            if change != 'none':
                # 使用另一个客户端重放原Cookie；不能只凭退出后浏览器已清空Cookie判断。
                old_cookie_denied = (await probe.get('/api/v1/auth/me')).status_code == 401
                invalidated = old_cookie_denied and not await s.redis.exists('session:' + sid)
                assert invalidated, '正常改密或退出必须确实使原登录凭据失效'
            else:
                assert_same_source(await source_state(s), before)
                assert (await probe.get('/api/v1/auth/me')).status_code == 200
            # 改密/退出须在原请求仍等同一持锁者时完成，而非释放后才发生。
            await observed_request_wait(s, holder_pid, pending, boundary, requester_pid)
        finally:
            await holder.rollback()
            result = await asyncio.wait_for(pending, 30)

    after = await source_state(s)
    expected_status = 200 if change == 'none' else 401
    if change == 'none':
        intended_change_only = after != before
        if result.status_code == expected_status:
            assert_normal_role_change_only(s, before, after, name)
            assert (await probe.get('/api/v1/auth/me')).status_code == 401
            assert not await s.redis.exists('session:' + sid)
    else:
        intended_change_only = after == expected
    print('RBAC_WAITING_SESSION_BOUNDARY ' + json.dumps({
        'boundary': boundary, 'change': change, 'actual_status': result.status_code,
        'expected_status': expected_status, 'real_blocker_observed': True,
        'blocker_pid': holder_pid, 'requester_pid': requester_pid,
        'same_request_still_waited_after_action': True,
        'original_cookie_invalidated_before_release': invalidated,
        'only_authorized_changes': intended_change_only,
    }, sort_keys=True))
    assert result.status_code == expected_status
    if change != 'none':
        assert_same_source(after, expected)
