"""公共登录核对等经办账号行锁期间退出；真实Cookie及薪资来源，服务器独立基线。"""
import asyncio
from copy import deepcopy
import json
import re

import pytest
from sqlalchemy import select, text

from app.models.system import User
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_salary_actor_department_waiting_access import (
    salary_department_writer, history, source_state, assert_normal_save,
    profile_url, plan_url,
)


async def users_state(s):
    # 只在内存比较，失败时不展开口令摘要。
    async with s.factory() as db:
        return {row['id']: deepcopy(dict(row))
                for row in (await db.execute(select(User.__table__))).mappings()}


def assert_unchanged(actual, expected, message):
    unchanged = actual == expected
    assert unchanged, message


async def observe_actor_login_wait(s, holder_pid, pending, requester_pid=None):
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text(
                "SELECT pid, query, wait_event FROM pg_stat_activity "
                "WHERE datname=current_database() AND wait_event_type='Lock' "
                "AND :holder=ANY(pg_blocking_pids(pid))"
            ), {'holder': holder_pid})).mappings().all()
        for row in rows:
            query = row['query'].lower()
            if (re.search(r'\bfrom\s+"?app_user"?\b', query) and 'for update' in query
                    and row['wait_event'] != 'advisory'
                    and (requester_pid is None or row['pid'] == requester_pid)):
                assert not pending.done(), '原请求已结束，不能作为登录行等待证据'
                return row['pid']
        if pending.done():
            raise AssertionError('请求没有等待指定经办账号行，不能作为登录核对反例')
        await asyncio.sleep(.025)
    raise AssertionError('没有指定持锁连接阻塞经办User FOR UPDATE的真实证据')


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', [
    pytest.param('profile', 'none', id='profile-none'),
    pytest.param('profile', 'logout', id='profile-logout'),
    pytest.param('annual_plan', 'none', id='annual-plan-none'),
    pytest.param('annual_plan', 'logout', id='annual-plan-logout'),
])
async def test_salary_login_rechecks_logout_after_actor_user_wait(salary_department_writer, operation, change):
    s = salary_department_writer
    worker, target = s.sa_worker, s.people[1]
    assert s.people[0] != target
    sid = worker.cookies.get('session_id')
    assert sid and await s.redis.exists('session:' + sid)
    salary_history = await history(worker, profile_url(target))
    plan_history = await history(worker, plan_url(target))
    if operation == 'profile':
        method, path = 'PUT', f'/api/v1/hr/employees/{target}/salary-profile'
        payload = dict(expected_configuration_token=salary_history['configuration_token'],
            effective_from='2027-01-01', monthly_salary=None, annual_salary='144000',
            annual_payout_mode='monthly', monthly_payout_ratio='1')
    else:
        method, path = 'POST', plan_url(target)
        payload = dict(expected_configuration_token=plan_history['configuration_token'],
            month_ratios=[dict(month=6, ratio='0.4'), dict(month=12, ratio='0.6')],
            reason='经办登录等待核对后的新年度计划')
    probe = s.client()
    probe.cookies.set('session_id', sid)
    assert (await probe.get('/api/v1/auth/me')).status_code == 200
    before, before_users = await source_state(s), await users_state(s)
    assert before_users[s.uid]['employee_id'] == s.people[0]
    assert before_users[s.uid]['status'] == 'active'
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        # 只持经办User行；不持目标员工、档案、计划或维护占表锁。
        await holder.execute(select(User.id).where(User.id == s.uid).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(worker.request(method, path, json=payload))
        invalidated = False
        try:
            requester_pid = await observe_actor_login_wait(s, holder_pid, pending)
            if change == 'logout':
                exited = await asyncio.wait_for(worker.post('/api/v1/auth/logout'), 15)
                assert exited.status_code == 200
                old_cookie_status = (await probe.get('/api/v1/auth/me')).status_code
                invalidated = old_cookie_status == 401 and not await s.redis.exists('session:' + sid)
                assert invalidated, '须重放原Cookie确认退出，不能只凭浏览器Cookie已清空'
            else:
                old_cookie_status = (await probe.get('/api/v1/auth/me')).status_code
                assert old_cookie_status == 200
                assert worker.cookies.get('session_id') == sid
            assert_unchanged(await users_state(s), before_users, '退出或等待不应改写数据库账号资料')
            assert_unchanged(await source_state(s), before, '释放等待前薪资及原来源不应改变')
            assert (await history(s.admin, profile_url(target)))['configuration_token'] == salary_history['configuration_token']
            assert (await history(s.admin, plan_url(target)))['configuration_token'] == plan_history['configuration_token']
            # 退出必须在同一保存仍等待同一账号行时完成。
            await observe_actor_login_wait(s, holder_pid, pending, requester_pid)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after, after_users = await source_state(s), await users_state(s)
        expected_status = 401 if change == 'logout' else 200 if operation == 'profile' else 201
        print(json.dumps(dict(proof='LOGIN_ACTOR_USER_WAIT_LOGOUT', operation=operation, change=change,
            stage='authentication_actor_user_for_update', holder_pid=holder_pid, requester_pid=requester_pid,
            actual_actor_user_wait=True, same_request_waited_after_action=True,
            original_cookie_status_before_release=old_cookie_status,
            original_cookie_invalidated_before_release=invalidated,
            status=response.status_code, expected_status=expected_status,
            all_sources_unchanged=after == before, business_changed=after != before,
            all_users_unchanged=after_users == before_users,
            actor_binding_unchanged=after_users[s.uid]['employee_id'] == before_users[s.uid]['employee_id'],
            session_version_unchanged=after_users[s.uid]['session_version'] == before_users[s.uid]['session_version'])))
        assert response.status_code == expected_status
        assert_unchanged(after_users, before_users, '保存不应修改经办或其他数据库账号资料')
        if change == 'logout':
            assert_unchanged(after, before, '退出后原保存必须拒绝且全部薪资来源保持')
        else:
            assert_normal_save(s, operation, payload, response, before, after, salary_history['items'])
            current = await history(s.admin, profile_url(target) if operation == 'profile' else plan_url(target))
            assert current['total'] == 2 and current['items'][0]['id'] == response.json()['id']
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            try:
                await asyncio.wait_for(asyncio.shield(pending), 30)
            except Exception:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
