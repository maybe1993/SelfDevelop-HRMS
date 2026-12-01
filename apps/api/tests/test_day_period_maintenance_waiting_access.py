"""归属新增的维护事务占表等待：与考勤业务输入闸分开记录。"""
import asyncio
import json

import pytest
from sqlalchemy import text

from tests.test_day_period_waiting_access import (
    accounts, payroll_transactions, day_period_writer,  # noqa: F401
    change_day_period_access, day_period_command, day_period_state, day_period_preservation,
    finish_day_period_tasks, normal_day_period_effect,
)
from tests.test_training_write_access import wait_for_holder


# 仅固定本次归属版本表，不接受请求输入作为表名。
TABLE = 'attendance_day_version'
LOCK_SQL = 'LOCK TABLE "attendance_day_version" IN SHARE MODE'


async def observe_day_version_insert_wait(s, holder_pid, pending):
    await wait_for_holder(s, holder_pid, pending)
    async with s.factory() as db:
        rows = (await db.execute(text("""
            SELECT a.query,
              EXISTS (SELECT 1 FROM pg_locks h
                WHERE h.pid=:holder AND h.relation=to_regclass(:table)
                  AND h.mode='ShareLock' AND h.granted) AS holder_share,
              EXISTS (SELECT 1 FROM pg_locks w
                WHERE w.pid=a.pid AND w.relation=to_regclass(:table)
                  AND w.mode='RowExclusiveLock' AND NOT w.granted) AS actual_insert_wait
            FROM pg_stat_activity a
            WHERE a.datname=current_database() AND a.wait_event_type='Lock'
              AND :holder=ANY(pg_blocking_pids(a.pid))
        """), dict(holder=holder_pid, table=TABLE))).mappings().all()
    assert len(rows) == 1, '维护事务没有唯一阻塞本次请求'
    row = rows[0]
    assert row['holder_share'] and row['actual_insert_wait']
    assert 'INSERT INTO' in row['query'].upper() and TABLE in row['query']
    assert not pending.done(), '必须仍在真实INSERT处等待，不能用客户端暂停替代'


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ('none', 'permission'))
async def test_day_version_rechecks_login_after_maintenance_insert_wait(day_period_writer, change):
    s = day_period_writer
    path, body, normal_status = day_period_command(s, 'day_save')
    assert normal_status == 201
    before = await day_period_state(s)
    holder = s.factory()
    pending = revocation = None
    try:
        await holder.begin()
        await holder.execute(text(LOCK_SQL))
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.dp_worker.post(path, json=body))
        try:
            await observe_day_version_insert_wait(s, holder_pid, pending)
            if change == 'permission':
                revocation = asyncio.create_task(change_day_period_access(s, change))
                try:
                    await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('维护占表时撤权未完成；属于准备限制，不据此判断收权问题') from None
                await observe_day_version_insert_wait(s, holder_pid, pending)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await day_period_state(s)
        print(json.dumps(dict(proof='DAY_VERSION_MAINTENANCE_INSERT_WAIT', operation='day_save',
            change=change, stage='database_maintenance_table_share', table=TABLE,
            actual_insert_wait=True, holder_mode='ShareLock', waiter_mode='RowExclusiveLock',
            status=response.status_code, all_records_unchanged=after == before,
            changed_tables=[name for name in before if before[name] != after[name]],
            **day_period_preservation(before, after))))
        assert response.status_code == (201 if change == 'none' else 401)
        if change == 'none':
            normal_day_period_effect(s, 'day_save', response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        await finish_day_period_tasks(revocation, pending)
