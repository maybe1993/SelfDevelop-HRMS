"""配置表维护事务占表时，4个新建入口真实INSERT等待后的登录复核。"""
import asyncio
import json

import pytest
from sqlalchemy import text

from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts
from tests.test_last_thirteen_settings_waiting_access import (
    last_normal_effect, last_operation, last_request, last_settings_writer, last_state,
)
from tests.test_training_write_access import wait_for_holder


# 仅固定模型表；不接受请求参数或任意表名。这是维护事务表锁，非普通业务来源锁。
MAINTENANCE_TABLES = {
    'create_punch': ('punch_method', 'LOCK TABLE "punch_method" IN SHARE MODE'),
    'create_alert': ('exception_alert_rule', 'LOCK TABLE "exception_alert_rule" IN SHARE MODE'),
    'create_compliance': ('schedule_compliance', 'LOCK TABLE "schedule_compliance" IN SHARE MODE'),
    'create_comprehensive': ('comprehensive_hours_rule', 'LOCK TABLE "comprehensive_hours_rule" IN SHARE MODE'),
}


async def observed_insert_relation_wait(s, holder_pid, table, pending):
    await wait_for_holder(s, holder_pid, pending)
    async with s.factory() as db:
        waiting = (await db.execute(text("""
            SELECT a.pid, a.query,
              EXISTS (SELECT 1 FROM pg_locks h
                      WHERE h.pid = :holder AND h.relation = to_regclass(:table)
                        AND h.mode = 'ShareLock' AND h.granted) AS holder_share,
              EXISTS (SELECT 1 FROM pg_locks w
                      WHERE w.pid = a.pid AND w.relation = to_regclass(:table)
                        AND w.mode = 'RowExclusiveLock' AND NOT w.granted) AS insert_wait
            FROM pg_stat_activity a
            WHERE a.datname = current_database() AND a.wait_event_type = 'Lock'
              AND :holder = ANY(pg_blocking_pids(a.pid))
        """), dict(holder=holder_pid, table=table))).mappings().all()
    assert len(waiting) == 1, '维护锁没有唯一阻塞本次请求，不能作为INSERT等待证据'
    row = waiting[0]
    assert row['holder_share'] and row['insert_wait'], '未观察到配置表SHARE阻塞INSERT的RowExclusive'
    # SQL只用于内部断言，不打印SQL文本、绑定值或会话资料。
    assert 'INSERT INTO' in row['query'].upper() and table in row['query']
    assert not pending.done()


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', list(MAINTENANCE_TABLES))
@pytest.mark.parametrize('change', ['none', 'permission'])
async def test_last_four_settings_recheck_after_maintenance_table_insert_wait(last_settings_writer, operation, change):
    s = last_settings_writer
    table, lock_sql = MAINTENANCE_TABLES[operation]
    model, _, _, _, _, _, normal_status = last_operation(s, operation)
    assert model.__tablename__ == table and normal_status == 201
    before = await last_state(s)
    holder = s.factory()
    pending = None
    revocation = None
    try:
        await holder.begin()
        await holder.execute(text(lock_sql))
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(last_request(s, s.worker, operation))
        try:
            await observed_insert_relation_wait(s, holder_pid, table, pending)
            if change == 'permission':
                revocation = asyncio.create_task(patch_role(s.admin, s.rid,
                    {'permission_codes': ['attendance:read']}))
                try:
                    revoked = await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('维护表锁期间管理员撤权未及时完成；本项准备限制，不能据此认定收权漏洞') from None
                assert revoked.status_code == 200
                # 管理员已正常完成撤权时，原保存仍必须在同一实际INSERT处等待。
                await observed_insert_relation_wait(s, holder_pid, table, pending)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await last_state(s)
        print(json.dumps(dict(proof='LAST_FOUR_SETTINGS_MAINTENANCE_WAIT', operation=operation,
            stage='database_maintenance_table_share', table=table, change=change,
            actual_insert_wait=True, holder_mode='ShareLock', waiter_mode='RowExclusiveLock',
            status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (201 if change == 'none' else 401)
        if change == 'none':
            last_normal_effect(s, operation, response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        # 准备/断言失败也先释放表锁，再收齐真实请求，避免留下后台任务或未清记录。
        for task in (revocation, pending):
            if task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(task), 30)
                except Exception:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
