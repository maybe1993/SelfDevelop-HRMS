"""R17独立诊断：原第二版本FK等待→批次持账号FK锁→角色改权等待。

只收集真实数据库链；诊断完成不代表原权限反例通过。
"""
import asyncio
from copy import deepcopy
import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models.piecework import PieceworkVersion
from app.models.system import DataScopeRule, Permission, Role, RolePermission, User, UserRole
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_piecework_tax_waiting_access import (
    piece_tax_writer, business_state, operation_request, hold_insert_source,
    observed_insert_wait, normal_effect, PERMISSIONS, WAGE_TABLES, TAX_TABLES,
    PIECE_TABLES, old_rows_equal,
)


AUTH_MODELS = (User, Role, Permission, RolePermission, UserRole, DataScopeRule)


async def auth_state(s):
    async with s.factory() as db:
        return {model.__tablename__: {
            row['id']: deepcopy(dict(row))
            for row in (await db.execute(select(model.__table__))).mappings()}
            for model in AUTH_MODELS}


def require_flag(value, message):
    assert value, message


async def blocked_batches(s, holder_pid):
    async with s.factory() as db:
        return (await db.execute(text("""
            SELECT b.pid, b.query, b.wait_event,
              EXISTS (SELECT 1 FROM pg_locks w JOIN pg_locks h
                ON h.locktype=w.locktype AND h.transactionid=w.transactionid
                WHERE w.pid=b.pid AND h.pid=:holder AND NOT w.granted AND h.granted
                  AND w.locktype='transactionid' AND w.mode='ShareLock' AND h.mode='ExclusiveLock')
                AS source_transaction_edge,
              EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=b.pid AND l.granted
                AND l.relation=to_regclass('app_user') AND l.mode='RowShareLock') AS user_table_row_share
            FROM pg_stat_activity b WHERE b.datname=current_database()
              AND b.wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(b.pid))
        """), {'holder': holder_pid})).mappings().all()


async def actor_update_nowait_is_blocked(s):
    """独立只读锁探针，失败后立即回滚；不修改账号或替换认证。"""
    async with s.factory() as db:
        try:
            await db.execute(select(User.id).where(User.id == s.uid).with_for_update(nowait=True))
        except DBAPIError as exc:
            blocked = getattr(exc.orig, 'sqlstate', None) == '55P03'
            await db.rollback()
            require_flag(blocked, '账号锁探针出现非预期数据库错误；不输出原SQL或绑定值')
            return True
        await db.rollback()
        return False


async def observe_chain(s, holder_pid, batch_pid, pending, revocation):
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text("""
                SELECT r.pid, r.query, r.wait_event,
                  EXISTS (SELECT 1 FROM pg_locks w JOIN pg_locks h
                    ON h.locktype=w.locktype AND h.transactionid=w.transactionid
                    WHERE w.pid=r.pid AND h.pid=:batch AND NOT w.granted AND h.granted
                      AND w.locktype='transactionid' AND w.mode='ShareLock' AND h.mode='ExclusiveLock')
                    AS role_transaction_edge,
                  EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=r.pid AND l.granted
                    AND l.relation=to_regclass('app_user') AND l.mode='RowShareLock') AS role_user_table
                FROM pg_stat_activity r WHERE r.datname=current_database()
                  AND r.wait_event_type='Lock' AND :batch=ANY(pg_blocking_pids(r.pid))
            """), {'batch': batch_pid})).mappings().all()
        for row in rows:
            query = row['query'].lower()
            user_for_update = 'from app_user' in query and 'for update' in query
            if user_for_update and row['role_transaction_edge'] and row['role_user_table']:
                batches = await blocked_batches(s, holder_pid)
                same_batch = len(batches) == 1 and batches[0]['pid'] == batch_pid
                still_waiting = not pending.done() and not revocation.done()
                require_flag(same_batch and still_waiting, '三连接等待未同时成立，不能记录为完整链')
                return row['pid']
        if pending.done() or revocation.done():
            raise AssertionError('请求已结束，未观察到指定角色请求等待批次的账号锁链')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到角色改权真实等待批次；不能推定原超时原因')


async def cancel_observed_role(task):
    if task is None:
        return False
    if task.done():
        raise AssertionError('诊断收齐前角色变更已结束，不能按未完成撤权清理')
    task.cancel()
    try:
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 30)
    except asyncio.TimeoutError:
        raise AssertionError('诊断角色请求未能收齐，须保留准备限制') from None
    return task.cancelled()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'permission'])
async def test_piece_batch_role_wait_chain_diagnostic_only(piece_tax_writer, change):
    s = piece_tax_writer
    before, before_auth = await business_state(s), await auth_state(s)
    path, body, normal_status = operation_request(s, 'piece_batch')
    require_flag(len(body['entries']) == 2, '诊断必须使用原两人批次')
    async with s.factory() as db:
        members = (await db.scalars(select(UserRole.user_id).where(UserRole.role_id == s.rid))).all()
    require_flag(members == [s.uid], '目标角色必须只对应本次批次经办账号')
    fk_targets = {fk.target_fullname for fk in PieceworkVersion.__table__.c.created_by.foreign_keys}
    require_flag(fk_targets == {'app_user.id'}, '原created_by外键定义与诊断假设不符')
    holder = s.factory()
    pending = revocation = None
    batch_pid = role_pid = None
    role_cancelled = False
    try:
        await holder.begin()
        holder_pid = await hold_insert_source(s, holder, 'piece_batch')
        pending = asyncio.create_task(s.pt_worker.post(path, json=body))
        try:
            try:
                await observed_insert_wait(s, holder_pid, pending, 'piece_batch')
            except AssertionError:
                raise AssertionError('未满足原真实INSERT等待证据；不展开原SQL') from None
            batches = await blocked_batches(s, holder_pid)
            unique = len(batches) == 1
            require_flag(unique, '未唯一定位原第二版本INSERT等待')
            row = batches[0]
            batch_pid = row['pid']
            statement_matches = 'insert into payroll_piecework_version' in row['query'].lower()
            source_edge = bool(row['source_transaction_edge'])
            user_table_row_share = bool(row['user_table_row_share'])
            require_flag(statement_matches and source_edge and user_table_row_share,
                '源版本事务等待或批次账号表锁证据不足')
            actor_row_protected = await actor_update_nowait_is_blocked(s)
            require_flag(actor_row_protected, '批次尚未结束时，经办账号行未被实际保护')
            require_flag(await business_state(s) == before, '等待时不能看见本次尚未提交的计件变化')
            if change == 'permission':
                revocation = asyncio.create_task(patch_role(s.a, s.rid, dict(
                    permission_codes=[code for code in PERMISSIONS if code != 'payroll:piecework_write'])))
                role_pid = await observe_chain(s, holder_pid, batch_pid, pending, revocation)
            print(json.dumps(dict(proof='PIECEWORK_RBAC_WAIT_CHAIN_DIAGNOSTIC', change=change,
                diagnostic_only=True, operation='piece_batch', source_table='payroll_piecework_version',
                account_table='app_user', holder_pid=holder_pid, batch_pid=batch_pid, role_pid=role_pid,
                actual_source_insert_wait=True, source_transaction_edge=source_edge,
                batch_user_table_row_share=user_table_row_share, actor_update_nowait_blocked=actor_row_protected,
                created_by_model_fk_verified=True, role_chain_observed=role_pid is not None,
                role_change_completed=False, original_permission_assertion_evaluated=False)))
            # 收集完链以后先取消测试改权并回滚，再解开源记录，避免清理阶段制造升级互等。
            if revocation is not None:
                role_cancelled = await cancel_observed_role(revocation)
                require_flag(role_cancelled, '角色诊断请求未取消，不能安全解除源等待')
            require_flag(await auth_state(s) == before_auth, '取消诊断改权后账号角色未完整回滚')
        finally:
            try:
                if revocation is not None and not revocation.done():
                    await cancel_observed_role(revocation)
            finally:
                await holder.rollback()
                await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after, after_auth = await business_state(s), await auth_state(s)
        require_flag(response.status_code == normal_status, '诊断清理后正常批次未能收齐；不输出响应明细')
        # 正常对照沿用原业务断言；隐藏旧断言失败时可能展开的合成金额明细。
        try:
            normal_effect(s, 'piece_batch', body, response, before, after)
        except AssertionError:
            raise AssertionError('诊断清理后的正常批次未满足原业务保护断言') from None
        require_flag(after_auth == before_auth, '诊断不应留下账号角色变更')
        print(json.dumps(dict(proof='PIECEWORK_RBAC_WAIT_CHAIN_DIAGNOSTIC_CLEANUP', change=change,
            diagnostic_only=True, role_cancelled_before_source_release=role_cancelled,
            all_accounts_unchanged=after_auth == before_auth,
            old_wages_unchanged=old_rows_equal(before, after, WAGE_TABLES),
            existing_tax_sources_unchanged=old_rows_equal(before, after, TAX_TABLES),
            old_piecework_sources_unchanged=old_rows_equal(before, after, PIECE_TABLES),
            original_permission_assertion_evaluated=False)))
    finally:
        try:
            if revocation is not None and not revocation.done():
                await cancel_observed_role(revocation)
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
