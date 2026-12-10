"""浏览器打卡导入：多人批次真实输入闸等待，普通角色收权及退出独立检查。"""
import asyncio
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.api.deps import get_current_principal
from app.core.config import get_settings
from app.main import app
from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.system import DataScopeRule, Employee, Permission, Role, RolePermission, User, UserRole
from app.services.attendance_freshness import lock_sources
from app.services.punch_import import canonical_hash
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_day_period_waiting_access import (
    day_period_writer, day_period_state, day_period_preservation,
    observe_day_period_source_wait, finish_day_period_tasks,
)


PATH = '/api/v1/attendance/import/punches'
DAY = date(2026, 12, 15)
PERMISSIONS = ['attendance:read', 'attendance:import']
AUTH_MODELS = (User, Role, Permission, RolePermission, UserRole, DataScopeRule)


async def source_state(s):
    result = await day_period_state(s)
    async with s.factory() as db:
        result['attendance_import_batch'] = {
            (row['id'],): deepcopy(dict(row))
            for row in (await db.execute(select(AttendanceImportBatch.__table__))).mappings()}
    return result


async def auth_state(s):
    async with s.factory() as db:
        return {model.__tablename__: {
            (row['id'],): deepcopy(dict(row))
            for row in (await db.execute(select(model.__table__))).mappings()}
            for model in AUTH_MODELS}


def assert_unchanged(actual, expected, message):
    unchanged = actual == expected
    assert unchanged, message


@pytest_asyncio.fixture
async def browser_import_writer(day_period_writer):
    s = day_period_writer
    s.bi_source = 'browser-wait-' + uuid4().hex[:12]
    s.bi_batch = 'browser-batch-' + uuid4().hex
    s.bi_other = None
    s.bi_records = []
    try:
        assert s.bi_source not in get_settings().ATTENDANCE_IMPORT_CLIENT_KEYS
        assert s.bi_source.casefold() != 'makeup_approval'
        async with s.factory() as db:
            actor = await db.get(Employee, s.eid)
            person = Employee(employee_no='BI-' + uuid4().hex[:20], name='浏览器导入的另一位合成员工',
                status='active', hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
            db.add(person)
            await db.flush()
            s.bi_other = person.id
            assert len({s.eid, s.bi_other, s.dp_other}) == 3
            s.bi_people = {actor.employee_no: actor.id, person.employee_no: person.id}
            for number in s.bi_people:
                for suffix, minute, kind in [('IN', '09:00', 'punch_in'), ('OUT', '18:00', 'punch_out')]:
                    s.bi_records.append(dict(external_id=number + '-' + suffix,
                        employee_no=number, work_date=str(DAY), punch_minute=minute, punch_type=kind))
            assert not await db.scalar(select(AttendanceImportBatch.id).where(
                AttendanceImportBatch.source_system == s.bi_source))
            assert not await db.scalar(select(PunchRecord.id).where(PunchRecord.source_system == s.bi_source))
            await db.commit()
        # 上层准备工资及锁定时需要管理权限；本次经办必须正常改成仅查看/导入并重新登录。
        changed = await patch_role(s.admin, s.rid, dict(permission_codes=PERMISSIONS, data_scope_type='company'))
        assert changed.status_code == 200
        s.bi_worker, response = await s.login()
        assert response.status_code == 200 and s.bi_worker.cookies.get('session_id')
        me = await s.bi_worker.get('/api/v1/auth/me')
        assert me.status_code == 200
        assert me.json()['is_super'] is False and me.json()['employee_id'] == s.eid
        assert set(me.json()['permissions']) == set(PERMISSIONS)
        assert me.json()['data_scope_unrestricted'] is True
        assert get_current_principal not in app.dependency_overrides
        assert 'X-HRMS-Trusted-Attendance-Test' not in s.bi_worker.headers
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.source_system == s.bi_source,
                PunchRecord.external_id.in_([row['external_id'] for row in s.bi_records])))
            await db.execute(delete(AttendanceImportBatch).where(
                AttendanceImportBatch.source_system == s.bi_source,
                AttendanceImportBatch.client_batch_no == s.bi_batch))
            if s.bi_other is not None:
                await db.execute(delete(Employee).where(Employee.id == s.bi_other))
            await db.commit()


async def change_access(s, change):
    if change == 'permission':
        response = await patch_role(s.admin, s.rid, {'permission_codes': ['attendance:read']})
    elif change == 'scope':
        response = await patch_role(s.admin, s.rid, {'data_scope_type': 'self'})
    elif change == 'disabled':
        response = await patch_user(s.admin, s.uid, {'status': 'disabled'})
    else:
        assert change == 'logout'
        response = await s.bi_worker.post('/api/v1/auth/logout')
    assert response.status_code == 200


def assert_normal_import(s, body, response, before, after):
    expected = deepcopy(before)
    result = response.json()
    batch_no = 'IMP-' + canonical_hash([s.bi_source, s.bi_batch])
    assert result == dict(batch_no=batch_no, total_rows=4, success_rows=4, duplicate_rows=0,
        failed_rows=0, error_summary={}, errors=[], status='success')
    batch_keys = set(after['attendance_import_batch']) - set(before['attendance_import_batch'])
    assert len(batch_keys) == 1
    key = next(iter(batch_keys))
    batch = after['attendance_import_batch'][key]
    assert batch == dict(id=key[0], batch_no=batch_no, source_system=s.bi_source,
        authenticated_device=False, request_hash=canonical_hash(body), client_batch_no=s.bi_batch,
        mapping_version='v1', work_date=None, status='success', total_rows=4,
        success_rows=4, duplicate_rows=0, failed_rows=0, errors='[]', submitted_by=s.eid,
        created_at=batch['created_at'], updated_at=batch['updated_at'])
    assert batch['created_at'] is not None and batch['updated_at'] is not None
    expected['attendance_import_batch'][key] = batch
    card_keys = set(after['punch_record']) - set(before['punch_record'])
    assert len(card_keys) == 4
    wanted = {row['external_id']: row for row in s.bi_records}
    found = set()
    for key in card_keys:
        row = after['punch_record'][key]
        declared = wanted[row['external_id']]
        found.add(row['external_id'])
        employee_id = s.bi_people[declared['employee_no']]
        minute = 540 if declared['punch_type'] == 'punch_in' else 1080
        assert row == dict(id=key[0], employee_id=employee_id, work_date=DAY,
            punch_type=declared['punch_type'], punch_minute=minute, source_system=s.bi_source,
            external_id=declared['external_id'], content_hash=canonical_hash(
                [str(employee_id), str(DAY), str(minute), declared['punch_type']]),
            import_batch_id=batch['id'], manually_corrected=False, remark=None,
            makeup_revocation=None, replacement_punch_id=None,
            occurred_at=None, source_time_raw=None, source_time_policy_id=None,
            group_timezone_history_id=None, source_utc_offset_minutes=None, local_timezone=None,
            created_at=row['created_at'], updated_at=row['updated_at'])
        assert row['created_at'] is not None and row['updated_at'] is not None
        expected['punch_record'][key] = row
    assert found == set(wanted)
    assert_unchanged(after, expected, '正常批次以外的原打卡、考勤或工资税费发生变化')


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'permission', 'scope', 'disabled', 'logout'])
async def test_browser_import_rechecks_access_after_real_source_wait(browser_import_writer, change):
    s = browser_import_writer
    body = dict(client_batch_no=s.bi_batch, mapping_version='v1', source_system=s.bi_source, records=s.bi_records)
    before = await source_state(s)
    original_auth = await auth_state(s)
    actor = original_auth['app_user'][(s.uid,)]
    assert actor['employee_id'] == s.eid and actor['status'] == 'active'
    assert before['payroll_task'][(s.tids[0],)]['status'] == 'locked'
    assert any(row['employee_id'] == s.eid and row['cumulative_income'] > 0
        and row['cumulative_tax_paid'] > 0 for row in before['tax_ledger'].values())
    assert before['attendance_lock'][(s.dp_keep_lock,)]['employee_ids'] == [s.dp_other]
    assert any(row['employee_id'] == s.dp_other and row['actual_minutes'] == 137
        and row['late_minutes'] == 9 for row in before['daily_attendance'].values())
    sid = s.bi_worker.cookies.get('session_id')
    probe = s.client()
    probe.cookies.set('session_id', sid)
    assert (await probe.get('/api/v1/auth/me')).status_code == 200
    holder = s.factory()
    pending = revocation = None
    try:
        await holder.begin()
        await lock_sources(holder)
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.bi_worker.post(PATH, json=body))
        try:
            await observe_day_period_source_wait(s, holder_pid, pending)
            if change != 'none':
                revocation = asyncio.create_task(change_access(s, change))
                try:
                    await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('等待中管理员变更或退出未完成，属于准备限制') from None
            expected_auth = await auth_state(s)
            user = expected_auth['app_user'][(s.uid,)]
            assert user['employee_id'] == s.eid
            assert user['session_version'] == actor['session_version'] + (change in ('permission', 'scope', 'disabled'))
            assert user['status'] == ('disabled' if change == 'disabled' else 'active')
            role = expected_auth['role'][(s.rid,)]
            assert role['data_scope_type'] == ('self' if change == 'scope' else 'company')
            codes = {expected_auth['permission'][(row['permission_id'],)]['code']
                for row in expected_auth['role_permission'].values() if row['role_id'] == s.rid}
            assert codes == ({'attendance:read'} if change == 'permission' else set(PERMISSIONS))
            old_cookie_status = (await probe.get('/api/v1/auth/me')).status_code
            assert old_cookie_status == (200 if change == 'none' else 401)
            if change in ('none', 'logout'):
                assert_unchanged(expected_auth, original_auth, '正常等待或退出不应改变数据库账号角色资料')
            if change != 'none':
                assert not await s.redis.exists('session:' + sid)
            assert_unchanged(await source_state(s), before, '释放等待前原业务资料不应改变')
            await observe_day_period_source_wait(s, holder_pid, pending)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after, after_auth = await source_state(s), await auth_state(s)
        print(json.dumps(dict(proof='BROWSER_PUNCH_IMPORT_SOURCE_WAIT', change=change,
            stage='attendance_input_advisory', actual_wait=True, holder_pid=holder_pid,
            status=response.status_code, expected_status=200 if change == 'none' else 401,
            original_cookie_status_before_release=old_cookie_status,
            session_version_changed=change in ('permission', 'scope', 'disabled'),
            all_records_unchanged=after == before, business_changed=after != before,
            changed_tables=[table for table in before if before[table] != after[table]],
            authorized_account_changes_preserved=after_auth == expected_auth,
            **day_period_preservation(before, after))))
        assert response.status_code == (200 if change == 'none' else 401)
        assert_unchanged(after_auth, expected_auth, '待处理导入不应再次改变账号角色资料')
        if change == 'none':
            assert_normal_import(s, body, response, before, after)
            current = await s.bi_worker.get('/api/v1/attendance/import/batches/' + response.json()['batch_no'])
            assert current.status_code == 200
            assert current.json()['total_rows'] == current.json()['success_rows'] == 4
            assert current.json()['status'] == 'success'
        else:
            assert_unchanged(after, before, '登录失效后的整批导入必须拒绝且不保存部分员工')
    finally:
        await holder.rollback()
        await holder.close()
        await finish_day_period_tasks(revocation, pending)
