"""新增当前经办账号忙的真实对照；不冒充原申请/批准/撤回退出基线。"""
import asyncio
import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models.system import User
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_request_contract import concurrent_requests  # noqa: F401
from tests.test_portal_leave_waiting_sessions import (
    approve, assert_same_source, normal_changes, request_body, source_state, submit_pending,
)


async def assert_actor_row_really_occupied(s, holder_pid):
    """独立连接实际碰到55P03，不伪造数据库异常或用暂停代替取锁。"""
    async with s.factory() as probe:
        assert await probe.scalar(text('SELECT pg_backend_pid()')) != holder_pid
        try:
            await probe.execute(select(User.id).where(User.id == s.uid).with_for_update(nowait=True))
        except DBAPIError as exc:
            actual_lock_not_available = getattr(exc.orig, 'sqlstate', None) == '55P03'
            await probe.rollback()
            assert actual_lock_not_available, '当前经办占用对照必须确为55P03，不得吞掉其他数据库错误'
        else:
            raise AssertionError('没有实际占用当前经办账号，不能作为忙时保护证据')


@pytest.mark.asyncio
@pytest.mark.parametrize('occupied', [False, True], ids=['actor-free-normal', 'actor-busy-retry'])
async def test_portal_actor_busy_rolls_back_without_invalidating_login_and_can_retry(concurrent_requests, occupied):
    s = concurrent_requests
    employee, response = await s.login()
    assert response.status_code == 200
    approver, response = await s.login(is_admin=True)
    assert response.status_code == 200
    async with s.factory() as db:
        eid = (await db.get(User, s.uid)).employee_id
    guard_iid, guard_nid = await submit_pending(s, employee, request_body('2026-11-02', '保留的旧请假审批'))
    await approve(s, approver, guard_iid, guard_nid)
    body = request_body('2026-11-04', '账号忙对照的待撤回请假')
    iid, nid = await submit_pending(s, employee, body)
    before = await source_state(s)
    sid = employee.cookies.get('session_id')
    assert sid and await s.redis.exists('session:' + sid)
    async with s.factory() as holder:
        await holder.begin()
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        if occupied:
            await holder.execute(select(User.id).where(User.id == s.uid).with_for_update())
            await assert_actor_row_really_occupied(s, holder_pid)
        try:
            response = await asyncio.wait_for(employee.post(f'/api/v1/my/requests/{iid}/withdraw',
                json={'comment': '真实账号忙对照'}), 15)
            after = await source_state(s)
            print('PORTAL_ACTOR_BUSY ' + json.dumps({'occupied': occupied,
                'stage': 'candidate_actor_nowait', 'actual_status': response.status_code,
                'business_unchanged': after == before, 'real_actor_row_occupied': occupied}, sort_keys=True))
            assert response.status_code == (409 if occupied else 200)
            if occupied:
                assert response.json()['code'] == 'ACCOUNT_BUSY'
                assert response.json()['message'] == '账号资料正在更新，请稍后重试，本次未保存'
                assert_same_source(after, before)
                await assert_actor_row_really_occupied(s, holder_pid)
            else:
                normal_changes(s, before, after, 'withdraw', iid, nid, eid, body)
            assert (await employee.get('/api/v1/auth/me')).status_code == 200
            assert await s.redis.exists('session:' + sid)
        finally:
            await holder.rollback()
    if occupied:
        # 账号空闲后仍用原有效登录重试；不重新登录、不补写已失败的半批记录。
        response = await employee.post(f'/api/v1/my/requests/{iid}/withdraw', json={'comment': '账号空闲后正常重试'})
        assert response.status_code == 200
        normal_changes(s, before, await source_state(s), 'withdraw', iid, nid, eid, body)

