"""一份打卡文件从暂存到回执，使用服务器的隔离数据库和真实账号。"""
from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.punch_file import PunchFile
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login


ROOT = '/api/v1/attendance/import/files'


@pytest_asyncio.fixture
async def workplace(accounts):
    s = accounts
    s.a, result = await s.login(is_admin=True)
    assert result.status_code == 200
    s.hr = await role_login(s, ['attendance:import'], {})
    s.file_id = str(uuid4())
    s.number = 'PF' + s.file_id[:12]
    s.url = f'{ROOT}/{s.file_id}'
    async with s.factory() as db:
        employee = Employee(employee_no=s.number, name='打卡文件测试', status='active')
        db.add(employee)
        await db.commit()
        s.employee_id = employee.id
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(PunchFile).where(PunchFile.id == s.file_id))
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.employee_id))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.client_batch_no == 'file-' + s.file_id))
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(
                select(AttendanceLock.id).where(AttendanceLock.name == s.file_id))))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.name == s.file_id))
            await db.execute(delete(Employee).where(Employee.id == s.employee_id))
            await db.commit()


def meta(s, total):
    return dict(client_file_id=s.file_id, file_sha256='a'*64, mapping_sha256='b'*64, total_rows=total)


def record(s, index):
    return dict(row_number=index+2, record=dict(
        external_id=f'{s.number}-{index}', employee_no=s.number, work_date='2026-01-15',
        punch_minute='09:00', punch_type='punch_in'))


def ok(result):
    assert result.status_code == 200, result.text[:300]
    return result.json()


async def stored(s):
    async with s.factory() as db:
        punches = await db.scalar(select(func.count()).select_from(PunchRecord).where(PunchRecord.employee_id == s.employee_id))
        batches = await db.scalar(select(func.count()).select_from(AttendanceImportBatch).where(
            AttendanceImportBatch.client_batch_no == 'file-' + s.file_id))
        return punches, batches


@pytest.mark.asyncio
async def test_resume_one_file_and_recover_original_receipt(workplace):
    s = workplace
    payload = meta(s, 1004)
    ok(await s.hr.post(ROOT, json=payload))
    first = {'rows': [record(s, n) for n in range(1000)]}
    assert ok(await s.hr.put(s.url + '/chunks/1', json=first))['received_chunks'] == [1]
    assert (await s.hr.post(s.url + '/precheck')).status_code == 409
    assert (await s.hr.post(s.url + '/confirm')).status_code == 409
    assert await stored(s) == (0, 0)
    assert ok(await s.hr.post(ROOT, json=payload))['received_chunks'] == [1]
    ok(await s.hr.put(s.url+'/chunks/1', json=first))
    duplicate = dict(row_number=1005, record=first['rows'][0]['record'])
    invalid = record(s, 1006)
    invalid['record']['punch_minute'] = '需要核对'
    blank = record(s, 1007)
    blank['record']['employee_no'] = ' '
    oversized_time = record(s, 1008)
    oversized_time['record']['punch_minute'] = 2**31
    ok(await s.hr.put(s.url+'/chunks/2', json={'rows':[duplicate, invalid, blank, oversized_time]}))
    preview = ok(await s.hr.post(s.url+'/precheck'))
    assert preview['state'] == 'ready'
    assert preview['report']['success_rows'] == 1000 and preview['report']['duplicate_rows'] == 1
    assert preview['report']['errors'][0]['row_number'] == 1008
    assert await stored(s) == (0, 0)
    committed = ok(await s.hr.post(s.url+'/confirm'))
    assert committed['state'] == 'completed' and committed['report']['failed_rows'] == 3
    assert committed['report']['errors'] == preview['report']['errors']
    assert ok(await s.hr.post(s.url+'/confirm')) == ok(await s.hr.get(s.url)) == committed
    assert await stored(s) == (1000, 1)


@pytest.mark.asyncio
async def test_same_number_conflict_in_later_chunk_is_atomic(workplace):
    s = workplace
    ok(await s.hr.post(ROOT, json=meta(s, 1001)))
    rows = [record(s, i) for i in range(1000)]
    ok(await s.hr.put(s.url+'/chunks/1', json={'rows':rows}))
    row = record(s, 1000)
    row['record']['external_id'] = rows[0]['record']['external_id']
    row['record']['punch_minute'] = '10:00'
    ok(await s.hr.put(s.url+'/chunks/2', json={'rows':[row]}))
    assert (await s.hr.post(s.url+'/precheck')).status_code == 409
    assert await stored(s) == (0, 0)


@pytest.mark.asyncio
async def test_changes_after_preview_and_role_visibility(workplace):
    s = workplace
    ok(await s.hr.post(ROOT, json=meta(s, 1)))
    assert (await s.a.get(s.url)).status_code == 404
    row = record(s, 0)
    ok(await s.hr.put(s.url+'/chunks/1', json={'rows':[row]}))
    ok(await s.hr.post(s.url+'/precheck'))
    async with s.factory() as db:
        lock = AttendanceLock(name=s.file_id, start_date=date(2026,1,15), end_date=date(2026,1,15),
                              employee_ids=[s.employee_id], created_by=s.aid, reason="测试锁定")
        db.add(lock)
        await db.flush()
        db.add(AttendanceLockEvent(lock_id=lock.id, action='locked', actor_id=s.aid, reason='已核对'))
        await db.commit()
    assert (await s.hr.post(s.url+'/confirm')).status_code == 409
    assert await stored(s) == (0, 0)
    reader = await role_login(s, ['attendance:read'], {})
    assert (await reader.get(s.url)).status_code == 403


@pytest.mark.asyncio
async def test_size_limit_and_changed_source(workplace):
    s = workplace
    assert (await s.hr.post(ROOT, json=meta(s, 200001))).status_code == 422
    ok(await s.hr.post(ROOT, json=meta(s, 200000)))
    assert (await s.hr.post(ROOT, json=meta(s, 100000))).status_code == 409
    assert (await s.hr.put(s.url+'/chunks/201', json={'rows':[record(s,0)]})).status_code == 409
    assert await stored(s) == (0, 0)


@pytest.mark.asyncio
async def test_small_import_counts_blank_employee_as_failed(workplace):
    s = workplace
    invalid = record(s, 0)['record']
    invalid['employee_no'] = '   '
    good = record(s, 1)['record']
    records = [invalid, good]
    base = '/api/v1/attendance/import'
    preview = ok(await s.hr.post(base+'/precheck', json={'records': records}))
    saved = ok(await s.hr.post(base+'/punches', json=dict(
        client_batch_no='file-'+s.file_id, source_system='browser_csv', mapping_version='v1', records=records)))
    for report in (preview, saved):
        assert report['failed_rows'] == report['success_rows'] == 1
        assert report['errors'][0]['field'] == 'employee_no' and report['errors'][0]['row_number'] == 1
    assert await stored(s) == (1, 1)
