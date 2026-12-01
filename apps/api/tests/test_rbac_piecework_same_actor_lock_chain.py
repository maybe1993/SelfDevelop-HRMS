"""同一真实经办的计件外键与角色保存：保留直接User强锁，防止中间弱锁升级成环。"""
import asyncio
from copy import deepcopy
import json
import re
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.system import DataScopeRule, Role, RolePermission, UserRole
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_piecework_tax_waiting_access import (
    MODELS, PERMISSIONS, PIECE_TABLES, TAX_TABLES, WAGE_TABLES, business_state,
    hold_insert_source, normal_effect, old_rows_equal, operation_request, piece_tax_writer,
)
from tests.test_rbac_waiting_session_boundaries import source_state as auth_state


async def complete_state(s):
    return await business_state(s), await auth_state(s)


def same_sources(actual, expected):
    unchanged = actual == expected
    assert unchanged, '计件、角色账号、原工资税费或审核资料发生额外变化'


async def same_actor_chain(s, holder_pid, batch, role, expected_pids=None):
    """只观察真实数据库链：角色→导入→独立来源事务；SQL内容不输出。"""
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text("""
                SELECT pid, query, wait_event, pg_blocking_pids(pid) AS blockers
                FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'
            """))).mappings().all()
        batches = [row for row in rows if holder_pid in row['blockers']
                   and re.search(r'\binsert\s+into\s+"?payroll_piecework_version"?\b', row['query'], re.I)]
        if len(batches) == 1:
            batch_pid = batches[0]['pid']
            roles = [row for row in rows if batch_pid in row['blockers']
                     and re.search(r'\bfrom\s+"?app_user"?\b', row['query'], re.I)
                     and re.search(r'\bfor\s+update\b', row['query'], re.I)
                     and not re.search(r'\bfor\s+no\s+key\s+update\b', row['query'], re.I)]
            if len(roles) == 1:
                pids = (batch_pid, roles[0]['pid'])
                assert len({holder_pid, *pids}) == 3
                assert not batch.done() and not role.done()
                assert all(row['wait_event'] != 'advisory' for row in (batches[0], roles[0]))
                assert roles[0]['blockers'] == [batch_pid], '角色请求须直接等计件事务，不能混入其他阻塞'
                if expected_pids is not None:
                    assert pids == expected_pids, '退出前后必须是同一对实际等待请求'
                return pids
        if batch.done() or role.done():
            raise AssertionError('没有形成所需真实两级等待，不能作为同账号锁升级检查')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到角色→计件→来源事务的真实等待链')


async def wait_batch_source(s, holder_pid, pending):
    for _ in range(600):
        async with s.factory() as db:
            count = await db.scalar(text("""
                SELECT count(*) FROM pg_stat_activity
                WHERE datname=current_database() AND wait_event_type='Lock'
                  AND :holder=ANY(pg_blocking_pids(pid))
                  AND query ~* 'insert[[:space:]]+into[[:space:]]+payroll_piecework_version'
            """), {'holder': holder_pid})
        if count == 1:
            assert not pending.done()
            return
        if pending.done():
            raise AssertionError('计件请求没有真正等到第二人的来源版本')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到计件INSERT实际等待，不能开始角色保存对照')


def role_create_only(before, after, body, response):
    expected = deepcopy(before)
    role_id = response.json()['id']
    row = after['role'][role_id]
    expected_row = dict(id=role_id, code=body['code'], name=body['name'], description=None,
        field_visibility={}, is_super=False, data_scope_type='self', status='active',
        created_at=row['created_at'], updated_at=row['updated_at'])
    correct = row == expected_row and role_id not in before['role'] and row['created_at'] is not None
    assert correct, '角色只应按指定内容新增，不能分配给自己或主动退出登录'
    expected['role'][role_id] = expected_row
    same_sources(after, expected)


async def collect_requests(*tasks):
    jobs = [task for task in tasks if task is not None]
    if not jobs:
        return []
    try:
        return await asyncio.wait_for(asyncio.gather(*jobs, return_exceptions=True), 45)
    except asyncio.TimeoutError:
        for task in jobs:
            if not task.done():
                task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        raise AssertionError('释放来源后请求仍未收齐；不能留下后台写入') from None


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'logout'])
async def test_same_actor_piecework_and_role_direct_user_lock_complete_without_upgrade_cycle(piece_tax_writer, change):
    s = piece_tax_writer
    # 先用正常管理员操作给已有普通角色开通管理，再重新登录；不把准备变化混入业务结果。
    changed = await patch_role(s.a, s.rid, {'permission_codes': [*PERMISSIONS, 'system:rbac']})
    assert changed.status_code == 200
    worker, response = await s.login()
    assert response.status_code == 200
    s.pt_worker = worker
    me = await worker.get('/api/v1/auth/me')
    assert me.status_code == 200
    assert me.json()['user_id'] == s.uid and not me.json()['is_super']
    assert set(me.json()['permissions']) == set(PERMISSIONS) | {'system:rbac'}
    sid = worker.cookies.get('session_id')
    assert sid and await s.redis.exists('session:' + sid)
    probe = s.client()
    probe.cookies.set('session_id', sid)
    path, batch_body, _ = operation_request(s, 'piece_batch')
    role_body = dict(code='actor_fk_' + uuid4().hex[:16], name='同账号等待检查的新角色',
                     data_scope_type='self', permission_codes=[], field_visibility={})
    before_business, before_auth = await complete_state(s)
    holder = s.factory()
    batch = role = None
    try:
        await holder.begin()
        holder_pid = await hold_insert_source(s, holder, 'piece_batch')
        batch = asyncio.create_task(worker.post(path, json=batch_body))
        try:
            await wait_batch_source(s, holder_pid, batch)
            role = asyncio.create_task(worker.post('/api/v1/rbac/roles', json=role_body))
            pids = await same_actor_chain(s, holder_pid, batch, role)
            same_sources(await complete_state(s), (before_business, before_auth))
            if change == 'logout':
                exited = await asyncio.wait_for(worker.post('/api/v1/auth/logout'), 15)
                assert exited.status_code == 200
                assert not await s.redis.exists('session:' + sid)
                assert (await probe.get('/api/v1/auth/me')).status_code == 401
                same_sources(await complete_state(s), (before_business, before_auth))
                await same_actor_chain(s, holder_pid, batch, role, pids)
            else:
                assert (await probe.get('/api/v1/auth/me')).status_code == 200
        finally:
            await holder.rollback()
            await holder.close()
        responses = await collect_requests(batch, role)
        after_business, after_auth = await complete_state(s)
        statuses = [getattr(result, 'status_code', None) for result in responses]
        print('SAME_ACTOR_FK_LOCK_CHAIN ' + json.dumps(dict(change=change, real_login=True,
            non_super=True, same_actor_and_cookie=True, actual_two_level_chain=True,
            source_holder_pid=holder_pid, batch_waiter_pid=pids[0], role_waiter_pid=pids[1],
            original_cookie_invalidated_before_release=change == 'logout',
            batch_status=statuses[0], role_status=statuses[1],
            request_exception_count=sum(isinstance(result, BaseException) for result in responses),
            business_unchanged=after_business == before_business, auth_unchanged=after_auth == before_auth,
            added_roles=len(after_auth['role'].keys() - before_auth['role'].keys()),
            added_piece_versions=len(after_business['payroll_piecework_version'].keys()
                                     - before_business['payroll_piecework_version'].keys()),
            old_auth_rows_unchanged=all(all(after_auth[table].get(key) == row for key, row in rows.items())
                                       for table, rows in before_auth.items()),
            old_wages_unchanged=old_rows_equal(before_business, after_business, WAGE_TABLES),
            existing_tax_sources_unchanged=old_rows_equal(before_business, after_business, TAX_TABLES),
            old_reviewed_piecework_unchanged=old_rows_equal(before_business, after_business, PIECE_TABLES),
            old_business_rows_unchanged=old_rows_equal(before_business, after_business, MODELS)), sort_keys=True))
        assert statuses == ([201, 201] if change == 'none' else [401, 401])
        if change == 'none':
            normal_effect(s, 'piece_batch', batch_body, responses[0], before_business, after_business)
            role_create_only(before_auth, after_auth, role_body, responses[1])
            assert (await probe.get('/api/v1/auth/me')).status_code == 200
            assert await s.redis.exists('session:' + sid)
        else:
            same_sources((after_business, after_auth), (before_business, before_auth))
    finally:
        await holder.rollback()
        await holder.close()
        await collect_requests(batch, role)
        # 只清本项具名新增角色；原fixture负责计件、工资、账号与登录清理。
        async with s.factory() as db:
            own_roles = select(Role.id).where(Role.code == role_body['code'])
            for model in (UserRole, RolePermission, DataScopeRule):
                await db.execute(delete(model).where(model.role_id.in_(own_roles)))
            await db.execute(delete(Role).where(Role.code == role_body['code']))
            await db.commit()
