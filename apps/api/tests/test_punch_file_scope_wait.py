"""仅在服务器隔离库运行的打卡文件确认角色回归。"""
import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.core.security import hash_password
from app.core.session import invalidate_sessions_for_users
from app.models.attendance import AttendanceImportBatch, DailyAttendance, PunchRecord
from app.models.hr import LifecycleEvent, TransferRecord
from app.models.punch_file import PunchFile, PunchFileChunk
from app.models.system import Employee, User, UserRole
from tests.rbac_client import patch_role
from tests.test_day_period_waiting_access import finish_day_period_tasks
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_punch_files import ROOT, department_import, meta, ok, record, workplace  # noqa: F401
from tests.test_training_write_access import wait_for_holder


@pytest_asyncio.fixture
async def file_scope_case(department_import):
    s = department_import
    case = SimpleNamespace(s=s, ready_id=str(uuid4()), colleague_no=s.number + '-colleague',
                           username=s.number + '-importer', reasons=(s.number + ' 合成调出', s.number + ' 合成调回'))
    case.file_ids = (s.file_id, case.ready_id)
    case.ready_path = f'{ROOT}/{case.ready_id}'
    case.batch_keys = tuple(f'file-{file_id}' for file_id in case.file_ids)
    async with s.factory.begin() as db:
        case.original_department = (await db.get(Employee, s.employee_id)).department_id
        case.next_department = (await db.get(Employee, s.outside_id)).department_id
        assert case.original_department != case.next_department
        colleague = Employee(employee_no=case.colleague_no, name='合成导入对象', status='active',
                             department_id=case.original_department)
        db.add(colleague)
        await db.flush()
        case.colleague_id = colleague.id
        user = User(username=case.username, password_hash=hash_password(s.password),
                    employee_id=colleague.id, status='active', must_change_password=False)
        db.add(user)
        await db.flush()
        case.other_uid = user.id
        db.add(UserRole(user_id=user.id, role_id=s.rid))
        db.add(DailyAttendance(employee_id=colleague.id, work_date=date(2026, 1, 15),
                               standard_minutes=480, actual_minutes=137))
    try:
        yield case
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchFile).where(PunchFile.id.in_(case.file_ids)))
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == case.colleague_id))
            await db.execute(delete(AttendanceImportBatch).where(
                AttendanceImportBatch.client_batch_no.in_(case.batch_keys)))
            await db.execute(delete(UserRole).where(UserRole.user_id == case.other_uid))
            await db.execute(delete(User).where(User.id == case.other_uid))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == case.colleague_id))
            await db.execute(delete(Employee).where(Employee.id == case.colleague_id))
            for model in (LifecycleEvent, TransferRecord):
                await db.execute(delete(model).where(
                    model.employee_id == s.employee_id, model.reason.in_(case.reasons)))
            (await db.get(Employee, s.employee_id)).department_id = case.original_department
        await invalidate_sessions_for_users(s.redis, [case.other_uid])


async def importer_login(case, *, uploader):
    s = case.s
    if uploader:
        client, auth = await s.login()
    else:
        client = s.client()
        auth = await client.post('/api/v1/auth/login', json={'username': case.username, 'password': s.password})
    assert auth.status_code == 200 and client.cookies.get('session_id')
    client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
    me = ok(await client.get('/api/v1/auth/me'))
    assert me['user_id'] == (s.uid if uploader else case.other_uid)
    assert me['employee_id'] == (s.employee_id if uploader else case.colleague_id)
    assert me['permissions'] == ['attendance:import']
    assert me['is_super'] is False and me['data_scope_unrestricted'] is False
    return client


async def stage_file(case, client, file_id, index):
    path = f'{ROOT}/{file_id}'
    row = record(case.s, index)
    row['record']['employee_no'] = case.colleague_no
    ok(await client.post(ROOT, json=meta(case.s, 1) | {'client_file_id': file_id}))
    ok(await client.put(f'{path}/chunks/1', json={'rows': [row]}))
    preview = ok(await client.post(f'{path}/precheck'))
    assert preview['state'] == 'ready' and preview['received_chunks'] == [1]
    assert preview['report']['success_rows'] == 1
    return preview


async def file_state(case):
    checks = (
        ('files', PunchFile, PunchFile.id.in_(case.file_ids), PunchFile.id),
        ('chunks', PunchFileChunk, PunchFileChunk.file_id.in_(case.file_ids), PunchFileChunk.file_id),
        ('batches', AttendanceImportBatch, AttendanceImportBatch.client_batch_no.in_(case.batch_keys),
         AttendanceImportBatch.client_batch_no),
        ('punches', PunchRecord, PunchRecord.employee_id == case.colleague_id, PunchRecord.id),
        ('daily', DailyAttendance, DailyAttendance.employee_id == case.colleague_id, DailyAttendance.id),
    )
    result = {}
    async with case.s.factory() as db:
        for key, model, criteria, sort in checks:
            rows = (await db.execute(select(model.__table__).where(criteria).order_by(sort))).mappings()
            result[key] = [dict(row) for row in rows]
    return result


def batch_path(receipt):
    return '/api/v1/attendance/import/batches/' + receipt['report']['batch_no']


def completed(response):
    receipt = ok(response)
    assert receipt['state'] == 'completed' and receipt['report']['success_rows'] == 1
    return receipt


async def transfer_uploader(case, department, reason):
    s = case.s
    response = await asyncio.wait_for(s.a.post(f'/api/v1/hr/employees/{s.employee_id}/lifecycle',
        json={'action': 'transfer', 'effective_date': '2026-01-15', 'department_id': department,
              'reason': reason}), timeout=20)
    assert response.status_code == 200 and response.json()['employee_id'] == s.employee_id
    async with s.factory() as db:
        assert await db.scalar(select(Employee.department_id).where(Employee.id == s.employee_id)) == department


async def observe_ready_confirmation(case, uploader, *, transfer):
    s = case.s
    original_cookie = uploader.cookies['session_id']
    async with s.factory() as db:
        version = await db.scalar(select(User.session_version).where(User.id == s.uid))
    pending = None
    try:
        async with s.factory() as blocker:
            # 人事调动和导入共用考勤输入闸。使用预查文件行等待来安排正常调动。
            locked = await blocker.scalar(select(PunchFile.id).where(PunchFile.id == case.ready_id)
                                          .with_for_update())
            assert locked == case.ready_id
            pid = await blocker.scalar(text('SELECT pg_backend_pid()'))
            pending = asyncio.create_task(uploader.post(f'{case.ready_path}/confirm'))
            try:
                await wait_for_holder(s, pid, pending)
                if transfer:
                    await transfer_uploader(case, case.next_department, case.reasons[0])
                    assert (await uploader.get('/api/v1/auth/me')).status_code == 200
                    assert uploader.cookies['session_id'] == original_cookie
                    async with s.factory() as db:
                        assert await db.scalar(select(User.session_version).where(User.id == s.uid)) == version
                    await wait_for_holder(s, pid, pending)
            finally:
                await blocker.rollback()
        return await asyncio.wait_for(asyncio.shield(pending), timeout=30)
    finally:
        await finish_day_period_tasks(pending)


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario', ['owner_waits', 'owner_transfers', 'other_importer'])
async def test_ready_file_confirmation_respects_current_department_and_uploader(file_scope_case, scenario):
    case = file_scope_case
    s = case.s
    uploader = await importer_login(case, uploader=True)
    await stage_file(case, uploader, s.file_id, 0)
    prior = completed(await uploader.post(f'{s.url}/confirm'))
    preview = await stage_file(case, uploader, case.ready_id, 1)
    other = await importer_login(case, uploader=False)
    prior_batch = ok(await other.get(batch_path(prior)))
    before = await file_state(case)
    assert len(before['batches']) == len(before['punches']) == len(before['daily']) == 1

    if scenario == 'other_importer':
        response = await other.post(f'{case.ready_path}/confirm')
    else:
        response = await observe_ready_confirmation(case, uploader, transfer=scenario == 'owner_transfers')

    if scenario == 'owner_waits':
        receipt = completed(response)
    else:
        assert response.status_code == 404 and 'report' not in response.json()
        verifier = await importer_login(case, uploader=False)
        assert ok(await verifier.get(batch_path(prior))) == prior_batch
        assert await file_state(case) == before
        if scenario == 'owner_transfers':
            moved = await importer_login(case, uploader=True)
            assert (await moved.get(case.ready_path)).status_code == 404
            assert (await moved.get(batch_path(prior))).status_code == 404
            await transfer_uploader(case, case.original_department, case.reasons[1])
        reopened = await importer_login(case, uploader=True)
        assert reopened.cookies['session_id'] != uploader.cookies['session_id']
        assert ok(await reopened.get(case.ready_path)) == preview
        assert ok(await reopened.get(s.url)) == prior
        assert await file_state(case) == before
        receipt = completed(await reopened.post(f'{case.ready_path}/confirm'))

    owner = await importer_login(case, uploader=True)
    verifier = await importer_login(case, uploader=False)
    assert ok(await owner.get(case.ready_path)) == receipt
    assert ok(await owner.get(s.url)) == prior
    assert ok(await verifier.get(batch_path(prior))) == prior_batch
    assert ok(await verifier.get(batch_path(receipt)))['success_rows'] == 1
    after = await file_state(case)
    assert after['daily'] == before['daily']
    assert len(after['batches']) == len(after['punches']) == 2
    saved_batch, = (row for row in after['batches'] if row['client_batch_no'] == f'file-{case.ready_id}')
    saved_punch, = (row for row in after['punches'] if row['import_batch_id'] == saved_batch['id'])
    assert (saved_batch['submitted_by'], saved_punch['employee_id'], saved_punch['external_id']) == (
        s.employee_id, case.colleague_id, f'{s.number}-1')
    for key, field in (('files', 'id'), ('chunks', 'file_id')):
        assert [row for row in after[key] if row[field] == s.file_id] == [
            row for row in before[key] if row[field] == s.file_id]
    for key in ('batches', 'punches'):
        assert all(row in after[key] for row in before[key])
    assert ok(await owner.post(f'{case.ready_path}/confirm')) == receipt
    assert await file_state(case) == after


@pytest.mark.asyncio
async def test_completed_file_confirmation_requires_current_import_permission(file_scope_case):
    case = file_scope_case
    s = case.s
    uploader = await importer_login(case, uploader=True)
    await stage_file(case, uploader, s.file_id, 0)
    receipt = completed(await uploader.post(f'{s.url}/confirm'))
    before = await file_state(case)
    assert len(before['batches']) == len(before['punches']) == 1
    verifier, auth = await s.login(is_admin=True)
    assert auth.status_code == 200
    original_batch = ok(await verifier.get(batch_path(receipt)))

    ok(await patch_role(s.a, s.rid, {'permission_codes': ['attendance:read']}))
    expired = await uploader.post(f'{s.url}/confirm')
    assert expired.status_code == 401 and 'report' not in expired.json()
    current, auth = await s.login()
    assert auth.status_code == 200
    assert ok(await current.get('/api/v1/auth/me'))['permissions'] == ['attendance:read']
    denied = await current.post(f'{s.url}/confirm')
    assert denied.status_code == 403 and denied.json()['permission'] == 'attendance:import'
    assert 'report' not in denied.json()
    independent, auth = await s.login(is_admin=True)
    assert auth.status_code == 200
    assert independent.cookies['session_id'] != verifier.cookies['session_id']
    assert ok(await independent.get(batch_path(receipt))) == original_batch
    assert await file_state(case) == before
