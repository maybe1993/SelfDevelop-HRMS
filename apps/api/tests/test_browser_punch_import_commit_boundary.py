"""浏览器导入的重试复核、账号忙回撤和部分错误；真实账号及数据库边界。"""
import asyncio
from copy import deepcopy
import json

import pytest
from sqlalchemy import select, text

from app.models.system import User
from app.services.attendance_freshness import lock_sources
from app.services.attendance_import import ERR_PERSON_NOT_FOUND
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_day_period_waiting_access import (  # noqa: F401
    day_period_writer, observe_day_period_source_wait, finish_day_period_tasks, day_period_preservation,
)
from tests.test_browser_punch_import_waiting_access import (
    browser_import_writer, source_state, auth_state, assert_unchanged, PATH,
)


def payload(s):
    return dict(client_batch_no=s.bi_batch, mapping_version='v1', source_system=s.bi_source,
                records=deepcopy(s.bi_records))


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'logout'])
async def test_browser_import_retry_rechecks_login_after_real_source_wait(browser_import_writer, change):
    s = browser_import_writer
    body = payload(s)
    first = await s.bi_worker.post(PATH, json=body)
    assert first.status_code == 200 and first.json()['success_rows'] == 4
    before, before_auth = await source_state(s), await auth_state(s)
    sid = s.bi_worker.cookies.get('session_id')
    probe = s.client()
    probe.cookies.set('session_id', sid)
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        await lock_sources(holder)
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.bi_worker.post(PATH, json=body))
        try:
            await observe_day_period_source_wait(s, holder_pid, pending)
            if change == 'logout':
                exited = await asyncio.wait_for(s.bi_worker.post('/api/v1/auth/logout'), 15)
                assert exited.status_code == 200
            cookie_status = (await probe.get('/api/v1/auth/me')).status_code
            assert cookie_status == (401 if change == 'logout' else 200)
            if change == 'logout':
                assert not await s.redis.exists('session:' + sid)
            assert_unchanged(await source_state(s), before, '原批次重试等待时原资料不应变化')
            await observe_day_period_source_wait(s, holder_pid, pending)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after, after_auth = await source_state(s), await auth_state(s)
        print(json.dumps(dict(proof='BROWSER_IMPORT_RETRY_SESSION_WAIT', change=change,
            stage='attendance_input_advisory_retry', actual_wait=True, holder_pid=holder_pid,
            status=response.status_code, original_cookie_status=cookie_status,
            all_sources_unchanged=after == before, all_accounts_unchanged=after_auth == before_auth)))
        assert response.status_code == (401 if change == 'logout' else 200)
        assert_unchanged(after, before, '重试不能新增或修改原批次及原打卡')
        assert_unchanged(after_auth, before_auth, '原批次重试不应改写账号角色')
        if change == 'none':
            assert response.json() == dict(batch_no=first.json()['batch_no'], total_rows=4,
                success_rows=0, duplicate_rows=4, failed_rows=0, error_summary={}, errors=[], status='duplicate')
    finally:
        await holder.rollback()
        await holder.close()
        await finish_day_period_tasks(pending)


@pytest.mark.asyncio
@pytest.mark.parametrize('busy', ['actor_row', 'actor_table'])
async def test_browser_import_account_busy_rolls_back_without_waiting(browser_import_writer, busy):
    s = browser_import_writer
    before, before_auth = await source_state(s), await auth_state(s)
    async with s.factory() as holder:
        await holder.begin()
        if busy == 'actor_row':
            await holder.execute(select(User.id).where(User.id == s.uid).with_for_update())
        else:
            # EXCLUSIVE允许最初普通SELECT，但会使末端ROW SHARE NOWAIT明确失败。
            await holder.execute(text('LOCK TABLE "app_user" IN EXCLUSIVE MODE'))
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        try:
            response = await asyncio.wait_for(s.bi_worker.post(PATH, json=payload(s)), 15)
        finally:
            await holder.rollback()
    after, after_auth = await source_state(s), await auth_state(s)
    print(json.dumps(dict(proof='BROWSER_IMPORT_ACCOUNT_BUSY_NOWAIT', busy=busy,
        stage='account_nowait_busy', holder_pid=holder_pid, status=response.status_code,
        code=response.json().get('code'), all_sources_unchanged=after == before,
        all_accounts_unchanged=after_auth == before_auth, **day_period_preservation(before, after))))
    assert response.status_code == 409 and response.json()['code'] == 'ACCOUNT_BUSY'
    assert_unchanged(after, before, '账号忙时应回撤整批，不能留下批次或卡片')
    assert_unchanged(after_auth, before_auth, '账号忙时不能更改账号或角色')


@pytest.mark.asyncio
async def test_browser_import_partial_error_and_retry_keep_original_counts(browser_import_writer):
    s = browser_import_writer
    body = payload(s)
    body['records'].append(dict(external_id=s.bi_batch + '-BAD', employee_no='MISSING-' + s.bi_source[-12:],
        work_date='2026-12-15', punch_minute='09:30', punch_type='punch_in'))
    before = await source_state(s)
    first = await s.bi_worker.post(PATH, json=body)
    assert first.status_code == 200
    value = first.json()
    assert (value['status'], value['total_rows'], value['success_rows'], value['duplicate_rows'], value['failed_rows']) == ('partial', 5, 4, 0, 1)
    assert value['error_summary'] == {ERR_PERSON_NOT_FOUND: 1}
    assert len(value['errors']) == 1 and value['errors'][0]['row_number'] == 5
    after = await source_state(s)
    expected = deepcopy(before)
    new_batches = set(after['attendance_import_batch']) - set(before['attendance_import_batch'])
    new_cards = set(after['punch_record']) - set(before['punch_record'])
    assert len(new_batches) == 1 and len(new_cards) == 4
    batch_key = next(iter(new_batches))
    batch = after['attendance_import_batch'][batch_key]
    assert batch['source_system'] == s.bi_source and batch['client_batch_no'] == s.bi_batch
    assert batch['total_rows'] == 5 and batch['success_rows'] == 4 and batch['failed_rows'] == 1
    assert batch['submitted_by'] == s.eid and batch['authenticated_device'] is False
    expected['attendance_import_batch'][batch_key] = batch
    declared = {row['external_id']: row for row in s.bi_records}
    for key in new_cards:
        row = after['punch_record'][key]
        source = declared[row['external_id']]
        assert row['employee_id'] == s.bi_people[source['employee_no']]
        assert row['source_system'] == s.bi_source and row['import_batch_id'] == batch['id']
        assert row['punch_minute'] == (540 if source['punch_type'] == 'punch_in' else 1080)
        assert row['punch_type'] == source['punch_type']
        expected['punch_record'][key] = row
    assert_unchanged(after, expected, '部分错误仅应保存原本可成功的四张卡及批次')
    retry = await s.bi_worker.post(PATH, json=body)
    assert retry.status_code == 200
    repeat = retry.json()
    assert (repeat['status'], repeat['total_rows'], repeat['success_rows'], repeat['duplicate_rows'], repeat['failed_rows']) == ('partial', 5, 0, 4, 1)
    assert repeat['errors'] == value['errors'] and repeat['error_summary'] == value['error_summary']
    assert_unchanged(await source_state(s), after, '部分错误重试不能改变原记录')
