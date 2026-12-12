"""一份打卡文件从暂存到回执，使用服务器的隔离数据库和真实账号。"""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, insert, select

from app.core.security import hash_password
from app.core.session import invalidate_sessions_for_users
from app.models.attendance import AttendanceGroup, AttendanceImportBatch, PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_file import PunchFile, PunchFileChunk
from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Department, Employee, User, UserRole
from tests.rbac_client import patch_role, patch_user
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
async def test_read_only_file_requests_preserve_upload_and_import_state(workplace):
    s = workplace

    # 用同一合成账号分别登录为只读和导入角色，单独核对功能权限。
    reader = await role_login(s, ['attendance:read'], {})
    assert ok(await reader.get('/api/v1/auth/me'))['permissions'] == ['attendance:read']
    refused = await reader.post(ROOT, json=meta(s, 1))
    assert refused.status_code == 403 and refused.json()['permission'] == 'attendance:import'
    async with s.factory() as db:
        assert await db.get(PunchFile, s.file_id) is None
    assert await stored(s) == (0, 0)

    s.hr = await role_login(s, ['attendance:import'], {})
    rows = [record(s, 0)]
    await upload_file(s, rows)
    preview = ok(await s.hr.post(s.url + '/precheck'))
    assert preview['state'] == 'ready' and preview['received_chunks'] == [1]
    assert preview['report']['success_rows'] == 1
    async with s.factory() as db:
        original_file = await db.get(PunchFile, s.file_id)
        original_chunk = await db.get(PunchFileChunk, (s.file_id, 1))
        assert original_file.owner_id == s.uid and original_chunk.rows == rows

    reader = await role_login(s, ['attendance:read'], {})
    assert ok(await reader.get('/api/v1/auth/me'))['permissions'] == ['attendance:read']
    for method, path, body in (
        ('GET', s.url, None),
        ('POST', ROOT, meta(s, 1)),
        ('PUT', s.url + '/chunks/1', {'rows': rows}),
        ('POST', s.url + '/precheck', None),
        ('POST', s.url + '/confirm', None),
    ):
        refused = await reader.request(method, path, json=body)
        assert refused.status_code == 403, (method, path, refused.status_code)
        assert refused.json()['permission'] == 'attendance:import'

    owner = await role_login(s, ['attendance:import'], {})
    assert owner.cookies.get('session_id') != reader.cookies.get('session_id')
    assert ok(await owner.get(s.url)) == preview
    async with s.factory() as db:
        current_file = await db.get(PunchFile, s.file_id)
        current_chunk = await db.get(PunchFileChunk, (s.file_id, 1))
        assert current_file.owner_id == original_file.owner_id
        assert current_file.updated_at == original_file.updated_at
        assert current_chunk.digest == original_chunk.digest
        assert current_chunk.rows == original_chunk.rows
    assert await stored(s) == (0, 0)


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


@pytest_asyncio.fixture
async def department_import(workplace):
    s = workplace
    async with s.factory() as db:
        own = Department(code=s.number+'A', name='打卡导入测试一组')
        other = Department(code=s.number+'B', name='打卡导入测试二组')
        db.add_all([own, other])
        await db.flush()
        (await db.get(Employee, s.employee_id)).department_id = own.id
        outside = Employee(employee_no=s.number+'B', name='范围外演示员工', status='active', department_id=other.id)
        db.add(outside)
        await db.commit()
        s.outside_number, s.outside_id = outside.employee_no, outside.id
        department_ids = [own.id, other.id]
    try:
        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
        ok(await patch_user(s.a, s.uid, {'employee_id': s.employee_id}))
        s.hr, response = await s.login()
        assert response.status_code == 200
        me = ok(await s.hr.get('/api/v1/auth/me'))
        assert me['permissions'] == ['attendance:import'] and not me['data_scope_unrestricted']
        yield s
    finally:
        ok(await patch_user(s.a, s.uid, {'clear_employee': True}))
        async with s.factory() as db:
            (await db.get(Employee, s.employee_id)).department_id = None
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.outside_id))
            await db.execute(delete(Employee).where(Employee.id == s.outside_id))
            await db.execute(delete(Department).where(Department.id.in_(department_ids)))
            await db.commit()


@pytest.mark.asyncio
async def test_punch_file_readback_follows_uploader_and_current_employee_scope(department_import):
    s = department_import
    ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
    uploader, response = await s.login()
    ok(response)

    other_username = s.number + 'reader'
    other_file_id = str(uuid4())
    other_url = f'{ROOT}/{other_file_id}'
    file_ids = (s.file_id, other_file_id)
    async with s.factory.begin() as db:
        other_user = User(username=other_username, password_hash=hash_password(s.password),
                          employee_id=s.outside_id, status='active', must_change_password=False)
        db.add(other_user)
        await db.flush()
        other_user_id = other_user.id
        db.add(UserRole(user_id=other_user_id, role_id=s.rid))

    try:
        other = s.client()
        ok(await other.post('/api/v1/auth/login', json={'username': other_username, 'password': s.password}))
        other.headers['X-CSRF-Token'] = other.cookies['csrf_token']
        for client, user_id in ((uploader, s.uid), (other, other_user_id)):
            me = ok(await client.get('/api/v1/auth/me'))
            assert me['user_id'] == user_id and me['is_super'] is False
            assert me['permissions'] == ['attendance:import'] and me['data_scope_unrestricted'] is True
        assert uploader.cookies['session_id'] != other.cookies['session_id']

        row = record(s, 0)
        row['record']['employee_no'] = s.outside_number
        for client, file_id, url in ((uploader, s.file_id, s.url), (other, other_file_id, other_url)):
            ok(await client.post(ROOT, json=meta(s, 1) | {'client_file_id': file_id}))
            staged = ok(await client.put(url + '/chunks/1', json={'rows': [row]}))
            assert staged['state'] == 'uploading' and staged['received_chunks'] == [1]
            assert ok(await client.get(url)) == staged

        assert (await other.get(s.url)).status_code == 404
        assert (await uploader.get(other_url)).status_code == 404
        preview = ok(await uploader.post(s.url + '/precheck'))
        assert preview['state'] == 'ready' and preview['report']['success_rows'] == 1
        assert ok(await uploader.get(s.url)) == preview
        assert (await other.get(s.url)).status_code == 404

        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
        limited, response = await s.login()
        ok(response)
        me = ok(await limited.get('/api/v1/auth/me'))
        assert me['user_id'] == s.uid and me['employee_id'] == s.employee_id
        assert me['permissions'] == ['attendance:import'] and me['data_scope_unrestricted'] is False
        assert (await limited.get(s.url)).status_code == 404

        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
        reopened, response = await s.login()
        ok(response)
        assert reopened.cookies['session_id'] != uploader.cookies['session_id']
        assert ok(await reopened.get(s.url)) == preview

        async with s.factory() as db:
            original = await db.get(PunchFile, s.file_id)
            independent = await db.get(PunchFile, other_file_id)
            assert (original.owner_id, original.state, original.scope_ids) == (s.uid, 'ready', [s.outside_id])
            assert (independent.owner_id, independent.state) == (other_user_id, 'uploading')
            for file_id in file_ids:
                chunk = await db.get(PunchFileChunk, (file_id, 1))
                assert chunk.rows == [row]
            assert (await db.scalars(select(PunchRecord.id).where(
                PunchRecord.external_id == row['record']['external_id']))).first() is None
            assert (await db.scalars(select(AttendanceImportBatch.id).where(
                AttendanceImportBatch.client_batch_no.in_([f'file-{file_id}' for file_id in file_ids])))).first() is None
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchFile).where(PunchFile.id == other_file_id))
            await db.execute(delete(UserRole).where(UserRole.user_id == other_user_id))
            await db.execute(delete(User).where(User.id == other_user_id))
        await invalidate_sessions_for_users(s.redis, [other_user_id])


@pytest.mark.asyncio
async def test_small_import_department_preview_blocks_whole_file_without_employee_details(department_import):
    s = department_import
    root = '/api/v1/attendance/import'
    allowed = record(s, 0)['record']
    for employee_no in (s.outside_number, s.number+'UNKNOWN'):
        second = {**record(s, 1)['record'], 'employee_no': employee_no}
        records = [allowed, second]
        preview = await s.hr.post(root+'/precheck', json={'records': records})
        saved = await s.hr.post(root+'/punches', json={
            'client_batch_no': 'file-'+s.file_id, 'source_system': 'browser_csv', 'records': records,
        })
        assert preview.status_code == saved.status_code == 404
        assert preview.json() == saved.json() == {
            'code': 'NOT_FOUND', 'message': '员工不存在或无权导入本次资料',
        }
        assert await stored(s) == (0, 0)


@pytest.mark.asyncio
async def test_small_import_department_format_errors_allow_partial_save(department_import):
    s = department_import
    root = '/api/v1/attendance/import'
    good = record(s, 0)['record']
    missing = {**record(s, 1)['record'], 'employee_no': '  '}
    bad_time = {**record(s, 2)['record'], 'punch_minute': '需要核对'}
    records = [good, missing, bad_time]
    preview = ok(await s.hr.post(root+'/precheck', json={'records': records}))
    assert await stored(s) == (0, 0)
    saved = ok(await s.hr.post(root+'/punches', json={
        'client_batch_no': 'file-'+s.file_id, 'source_system': 'browser_csv', 'records': records,
    }))
    assert preview['success_rows'] == saved['success_rows'] == 1
    assert preview['failed_rows'] == saved['failed_rows'] == 2
    assert preview['errors'] == saved['errors']
    assert saved['status'] == 'partial'
    assert await stored(s) == (1, 1)


@pytest.mark.asyncio
async def test_small_import_department_preview_checks_existing_record_owner(department_import):
    s = department_import
    root = '/api/v1/attendance/import'
    row = record(s, 0)['record']
    async with s.factory() as db:
        db.add(PunchRecord(employee_id=s.outside_id, work_date=date(2026, 1, 15), punch_minute=540,
                           punch_type='punch_in', source_system='browser_csv',
                           external_id=row['external_id'], content_hash='a'*64))
        await db.commit()
    preview = await s.hr.post(root+'/precheck', json={'records': [row]})
    saved = await s.hr.post(root+'/punches', json={
        'client_batch_no': 'file-'+s.file_id, 'source_system': 'browser_csv', 'records': [row],
    })
    assert preview.status_code == saved.status_code == 404
    assert preview.json() == saved.json() == {
        'code': 'NOT_FOUND', 'message': '记录不存在或无权导入本次资料',
    }
    assert await stored(s) == (0, 0)


SETTINGS = '/api/v1/attendance/settings'
SOURCE_SETTINGS = '/api/v1/attendance/import/source-time-settings'


@pytest_asyncio.fixture
async def timed_file(workplace):
    s = workplace
    s.manual_source = 'manual-' + s.file_id[:12]
    s.group_ids = []
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            # 正常保存的实际打卡引用这两个版本；先清掉本用例的演示打卡。
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.employee_id))
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(
                AttendanceGroupTimezoneHistory.employee_id == s.employee_id))
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id.in_(s.group_ids)))
            await db.execute(delete(PunchSourceTimeVersion).where(
                PunchSourceTimeVersion.source_system == s.manual_source))


async def set_source_mode(s, mode, previous=None):
    result = await s.a.post(f'{SOURCE_SETTINGS}/{s.manual_source}/versions',
                         json={'time_mode': mode, 'expected_version_id': previous})
    assert result.status_code == 201, result.text
    return result.json()['id']


async def set_group_time(s, day='2026-10-31', zone='America/New_York'):
    created = await s.a.post(SETTINGS + '/groups', json=dict(
        name=f'{s.number}-分组', scope_type='employee', scope_values=[s.employee_id], timezone=zone,
    ))
    assert created.status_code == 201, created.text
    group_id = created.json()['id']
    s.group_ids.append(group_id)
    result = await s.a.post(SETTINGS + '/group-timezone-effective', json=dict(
        group_id=group_id, employee_ids=[s.employee_id], effective_date=day, expected_timezone=zone,
    ))
    assert result.status_code == 201, result.text
    return result.json()['items'][0]['id']


def timed_row(s, index, value, work_date='2026-11-01'):
    item = record(s, index)
    item['record'].pop('punch_minute')
    item['record'].update(source_time=value, work_date=work_date)
    return item


async def upload_file(s, rows, *, source=None):
    payload = meta(s, len(rows))
    if source is not None:
        payload['source_system'] = source
    ok(await s.hr.post(ROOT, json=payload))
    for offset in range(0, len(rows), 1000):
        ok(await s.hr.put(s.url + f'/chunks/{offset//1000+1}', json={'rows': rows[offset:offset+1000]}))


@pytest.mark.asyncio
async def test_large_file_keeps_both_fall_back_instants_and_caches_effective_history_per_day(timed_file, monkeypatch):
    from app.services import punch_file

    s = timed_file
    history_id = await set_group_time(s)
    changed_history_id = await set_group_time(s, day='2026-11-03', zone='America/Chicago')
    source_version = await set_source_mode(s, 'explicit_offset')
    async with s.factory.begin() as db:
        history = await db.get(AttendanceGroupTimezoneHistory, history_id)
        await db.execute(insert(AttendanceGroupTimezoneHistory), [dict(
            employee_id=s.employee_id, group_id=history.group_id, group_name=history.group_name,
            timezone=history.timezone, scope_snapshot=history.scope_snapshot, created_by=s.aid,
            effective_date=date(2027, 1, 1) + timedelta(days=day)) for day in range(120)])
    loads = []
    load = punch_file.load_effective_group_timezones

    async def count_load(db, employee_days):
        found = await load(db, employee_days)
        assert found.keys() == employee_days
        loads.append({key: item.id if item else None for key, item in found.items()})
        return found

    monkeypatch.setattr(punch_file, 'load_effective_group_timezones', count_load)
    first = '2026-11-01T01:30:00-04:00'
    second = '2026-11-01T01:30:00-05:00'
    missing = '2026-10-30T01:30:00-04:00'
    changed = '2026-11-04T01:30:00-06:00'
    following = '2026-11-05T01:30:00-06:00'
    rows = [timed_row(s, index, first) for index in range(998)]
    rows.extend([
        timed_row(s, 998, changed, work_date='2026-11-04'),
        timed_row(s, 999, missing, work_date='2026-10-30'),
        timed_row(s, 1000, second),
        timed_row(s, 1001, missing, work_date='2026-10-30'),
        timed_row(s, 1002, following, work_date='2026-11-05'),
        timed_row(s, 1003, '2026-11-01T01:30:00'),
    ])
    expected_loads = [
        {(s.employee_id, date(2026, 11, 1)): history_id, (s.employee_id, date(2026, 11, 4)): changed_history_id,
         (s.employee_id, date(2026, 10, 30)): None},
        {(s.employee_id, date(2026, 11, 5)): changed_history_id},
    ]
    await upload_file(s, rows, source=s.manual_source)
    preview = ok(await s.hr.post(s.url+'/precheck'))
    assert preview['report']['success_rows'] == 1001 and preview['report']['failed_rows'] == 3
    assert [(error['row_number'], error['field']) for error in preview['report']['errors']] == [
        (rows[index]['row_number'], 'source_time') for index in (999, 1001, 1003)]
    assert loads == expected_loads
    assert await stored(s) == (0, 0)

    saved = ok(await s.hr.post(s.url+'/confirm'))
    assert saved['state'] == 'completed' and saved['report']['errors'] == preview['report']['errors']
    assert ok(await s.hr.post(s.url+'/confirm')) == saved == ok(await s.hr.get(s.url))
    assert loads == expected_loads * 2
    assert await stored(s) == (1001, 1)
    async with s.factory() as db:
        records = (await db.scalars(select(PunchRecord).where(PunchRecord.external_id.in_([
            rows[0]['record']['external_id'], rows[1000]['record']['external_id'],
        ])).order_by(PunchRecord.id))).all()
        assert [p.punch_minute for p in records] == [90, 90]
        assert [p.occurred_at for p in records] == [
            datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc),
            datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc),
        ]
        assert [p.source_time_raw for p in records] == [first, second]
        assert [p.source_utc_offset_minutes for p in records] == [-240, -300]
        assert all((p.group_timezone_history_id, p.source_time_policy_id, p.local_timezone, p.source_system) ==
                   (history_id, source_version, 'America/New_York', s.manual_source) for p in records)
        later_id = rows[998]['record']['external_id']
        later = (await db.scalars(select(PunchRecord).where(PunchRecord.source_system == s.manual_source,
                                                           PunchRecord.external_id == later_id))).one()
        assert (later.group_timezone_history_id, later.local_timezone, later.occurred_at) == (
            changed_history_id, 'America/Chicago', datetime(2026, 11, 4, 7, 30, tzinfo=timezone.utc))


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['source_policy', 'effective_timezone'])
async def test_changed_time_basis_requires_new_file_precheck(timed_file, change):
    s = timed_file
    await set_group_time(s, day='2026-10-30')
    version = await set_source_mode(s, 'beijing')
    await upload_file(s, [timed_row(s, 0, '2026-11-01T14:30:00')], source=s.manual_source)
    assert ok(await s.hr.post(s.url+'/precheck'))['report']['success_rows'] == 1
    if change == 'source_policy':
        await set_source_mode(s, 'beijing', version)
    else:
        await set_group_time(s, day='2026-10-31', zone='America/Chicago')
    rejected = await s.hr.post(s.url+'/confirm')
    assert rejected.status_code == 409 and '重新预查' in rejected.json()['message']
    assert await stored(s) == (0, 0)
    assert ok(await s.hr.post(s.url+'/precheck'))['report']['success_rows'] == 1
    assert ok(await s.hr.post(s.url+'/confirm'))['report']['success_rows'] == 1


@pytest.mark.asyncio
async def test_device_history_and_approval_source_cannot_be_opened_as_manual_file(timed_file, monkeypatch):
    s = timed_file
    assert (await s.hr.post(ROOT, json=meta(s, 1) | {'source_system': 'makeup_approval'})).status_code == 422
    assert (await s.hr.post(ROOT, json=meta(s, 1) | {'source_system': 'unregistered-' + s.file_id[:8]})).status_code == 422
    from pydantic import SecretStr
    from app.core.config import get_settings

    await set_source_mode(s, 'explicit_offset')
    with monkeypatch.context() as settings:
        settings.setattr(get_settings(), 'ATTENDANCE_IMPORT_CLIENT_KEYS',
                         {s.manual_source: {'device-v1': SecretStr('d'*32)}})
        signed = await s.hr.post(ROOT, json=meta(s, 1) | {'source_system': s.manual_source})
        assert signed.status_code == 403 and signed.json()['code'] == 'IMPORT_SOURCE_RESERVED'
    await upload_file(s, [timed_row(s, 0, '2026-11-01T01:30:00-04:00')], source=s.manual_source)
    async with s.factory.begin() as db:
        device = AttendanceImportBatch(batch_no=s.file_id, source_system=s.manual_source,
                                      authenticated_device=True, status='success')
        db.add(device)
        await db.flush()
        device_id = device.id
    try:
        denied = await s.hr.post(s.url+'/precheck')
        assert denied.status_code == 403 and denied.json()['code'] == 'IMPORT_SOURCE_RESERVED'
        assert (await s.hr.post(ROOT, json=meta(s, 1) | {'source_system': s.manual_source})).status_code == 403
        assert await stored(s) == (0, 0)
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.id == device_id))


@pytest.mark.asyncio
async def test_old_ready_file_without_time_snapshot_keeps_legacy_minutes(workplace):
    s = workplace
    await upload_file(s, [record(s, 0)])
    assert ok(await s.hr.post(s.url+'/precheck'))['state'] == 'ready'
    async with s.factory.begin() as db:
        file = await db.get(PunchFile, s.file_id)
        file.report = {key: value for key, value in file.report.items() if not key.startswith('_')}
    saved = ok(await s.hr.post(s.url+'/confirm'))
    assert saved['state'] == 'completed' and saved['report']['success_rows'] == 1
    async with s.factory() as db:
        punch = await db.scalar(select(PunchRecord).where(PunchRecord.employee_id == s.employee_id))
        assert punch.punch_minute == 540 and punch.occurred_at is None


@pytest.mark.asyncio
async def test_large_file_checks_other_department_before_time_errors(department_import):
    s = department_import
    outside = record(s, 0)
    outside['record']['employee_no'] = s.outside_number
    await upload_file(s, [outside])
    rejected = await s.hr.post(s.url+'/precheck')
    assert rejected.status_code == 404 and s.outside_number not in rejected.text
    assert await stored(s) == (0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize('method, suffix', [('get', ''), ('post', '/confirm'), ('post', '/precheck')])
async def test_completed_file_rechecks_access_before_sending_receipt(workplace, monkeypatch, method, suffix):
    """在测试内固定收权时点，不替换真实身份、权限校验或原回执。"""
    from app.api import punch_files

    s = workplace
    ok(await s.hr.post(ROOT, json=meta(s, 1)))
    ok(await s.hr.put(s.url + '/chunks/1', json={'rows': [record(s, 0)]}))
    ok(await s.hr.post(s.url + '/precheck'))
    original = ok(await s.hr.post(s.url + '/confirm'))
    assert original['state'] == 'completed' and await stored(s) == (1, 1)
    read = punch_files.receipt
    checks = []

    async def read_then_withdraw(db, file):
        result = await read(db, file)
        assert result == original
        change = await patch_role(s.a, s.rid, {'permission_codes': ['attendance:read']})
        assert change.status_code == 200, change.text
        checks.append(file.id)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(punch_files, 'receipt', read_then_withdraw)
        denied = await getattr(s.hr, method)(s.url + suffix)
    assert checks == [s.file_id]
    assert denied.status_code in (401, 403) and 'report' not in denied.json()
    assert original['report']['batch_no'] not in denied.text
    assert await stored(s) == (1, 1)
    readonly, login = await s.login()
    assert login.status_code == 200
    assert (await readonly.get(s.url)).status_code == 403
    owner = await role_login(s, ['attendance:import'], {})
    assert owner.cookies['session_id'] != s.hr.cookies.get('session_id')
    assert ok(await owner.get(s.url)) == original
    assert await stored(s) == (1, 1)
