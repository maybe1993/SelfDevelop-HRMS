"""使用真实登录、已签名设备和隔离库核对新卡时间与旧回执。"""
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendanceGroup, AttendanceImportBatch, PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Employee
from app.services import punch_source_time
from app.services.punch_import import canonical_hash
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_hs03_external import stream  # noqa: F401


IMPORT = '/api/v1/attendance/import'
FALL = '2026-11-01'


async def history(db, employee_id, group_id, actor, *, zone='America/New_York', start=date(2026, 3, 1)):
    row = AttendanceGroupTimezoneHistory(employee_id=employee_id, group_id=group_id, group_name='合成排班分组',
                                         timezone=zone, effective_date=start, scope_snapshot={}, created_by=actor)
    db.add(row)
    await db.flush()
    return row.id


@pytest_asyncio.fixture
async def small_import(accounts):
    s = accounts
    tag = uuid4().hex[:12]
    s.source = f'manual-{tag}'
    s.number = f'employee-{tag}'
    s.writer, login = await s.login(is_admin=True)
    assert login.status_code == 200
    s.reader, login = await s.login(is_admin=True)
    assert login.status_code == 200
    async with s.factory.begin() as db:
        employee = Employee(employee_no=s.number, name='合成员工', status='active')
        group = AttendanceGroup(name='合成排班分组', timezone='America/New_York')
        db.add_all([employee, group])
        await db.flush()
        s.eid, s.gid = employee.id, group.id
        s.history = await history(db, s.eid, s.gid, s.aid)
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system == s.source))
            await db.execute(delete(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == s.source))
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(AttendanceGroupTimezoneHistory.employee_id == s.eid))
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == s.gid))
            await db.execute(delete(Employee).where(Employee.id == s.eid))
            lock_ids = select(AttendanceLock.id).where(AttendanceLock.name == s.source)
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(lock_ids)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.name == s.source))


def row(s, identifier, work_date=FALL, **fields):
    return dict(external_id=identifier, employee_no=s.number, work_date=work_date, punch_type='punch_in', **fields)


def batch(s, identifier, records):
    return dict(source_system=s.source, mapping_version='v1', client_batch_no=identifier, records=records)


async def save_mode(client, source_system, mode, expected=None):
    answer = await client.post(f'{IMPORT}/source-time-settings/{source_system}/versions',
                               json=dict(time_mode=mode, expected_version_id=expected))
    assert answer.status_code == 201, answer.text
    return answer.json()['id']


async def precheck(s, records):
    response = await s.writer.post(IMPORT+'/precheck', json=dict(source_system=s.source, records=records))
    assert response.status_code == 200, response.text
    return response.json()


async def read_punches(s, employee_id):
    async with s.factory() as db:
        rows = await db.scalars(select(PunchRecord).where(PunchRecord.employee_id == employee_id).order_by(PunchRecord.id))
        return list(rows)


@pytest.mark.asyncio
async def test_local_time_rejects_repeat_and_gap_without_offset_and_stores_both_real_instants(small_import):
    s = small_import
    policy = await save_mode(s.writer, s.source, 'employee_local')
    records = [row(s, 'first', source_time='2026-11-01T01:30:15-04:00'),
               row(s, 'second', source_time='2026-11-01T01:30:15-05:00'),
               row(s, 'unresolved', source_time='2026-11-01T01:30'),
               row(s, 'gap', '2026-03-08', source_time='2026-03-08T02:30'),
               row(s, 'gap-with-offset', '2026-03-08', source_time='2026-03-08T02:30-05:00')]
    preview = await precheck(s, records)
    assert preview['success_rows'] == 2 and preview['failed_rows'] == 3
    assert [error['row_number'] for error in preview['errors']] == [3, 4, 5]
    assert '两次' in preview['errors'][0]['message'] and '跳过' in preview['errors'][1]['message']
    assert '不一致' in preview['errors'][2]['message']
    command = batch(s, 'fall-overlap', records)
    missing_preview = await s.writer.post(IMPORT+'/punches', json=command)
    assert missing_preview.status_code == 409 and missing_preview.json()['code'] == 'IMPORT_TIME_CONTEXT_CHANGED'
    assert await read_punches(s, s.eid) == []
    command['time_context_token'] = preview['time_context_token']
    saved = await s.writer.post(IMPORT+'/punches', json=command)
    assert saved.status_code == 200 and saved.json()['success_rows'] == 2
    original = await read_punches(s, s.eid)
    assert [card.occurred_at for card in original] == [datetime(2026, 11, 1, h, 30, 15, tzinfo=timezone.utc) for h in (5, 6)]
    assert [card.source_utc_offset_minutes for card in original] == [-240, -300]
    assert [card.source_time_raw for card in original] == [r['source_time'] for r in records[:2]]
    assert {card.punch_minute for card in original} == {90} and {card.work_date for card in original} == {date.fromisoformat(FALL)}
    assert {card.group_timezone_history_id for card in original} == {s.history}
    assert {card.source_time_policy_id for card in original} == {policy}
    assert {card.local_timezone for card in original} == {'America/New_York'}

    different_instant = [row(s, 'first', source_time='2026-11-01T01:30:15-05:00')]
    checked = await precheck(s, different_instant)
    refused = await s.reader.post(IMPORT+'/punches', json=batch(s, 'fall-conflict', different_instant)
                                  | {'time_context_token': checked['time_context_token']})
    assert refused.status_code == 409 and refused.json()['code'] == 'IMPORT_RECORD_CONFLICT'
    assert [card.occurred_at for card in await read_punches(s, s.eid)] == [card.occurred_at for card in original]


@pytest.mark.asyncio
async def test_small_import_rechecks_source_and_schedule_versions_and_keeps_beijing_provenance(small_import):
    s = small_import
    old_policy = await save_mode(s.writer, s.source, 'employee_local')
    records = [row(s, 'beijing', source_time='2026-11-01 13:30')]
    before = await precheck(s, records)
    new_policy = await save_mode(s.writer, s.source, 'beijing', old_policy)
    body = batch(s, 'context-changes', records) | {'time_context_token': before['time_context_token']}
    denied = await s.writer.post(IMPORT+'/punches', json=body)
    assert denied.status_code == 409 and denied.json()['code'] == 'IMPORT_TIME_CONTEXT_CHANGED'
    beijing = await precheck(s, records)
    assert beijing['success_rows'] == 1
    async with s.factory.begin() as db:
        new_history = await history(db, s.eid, s.gid, s.aid, zone='America/Los_Angeles', start=date.fromisoformat(FALL))
    denied = await s.writer.post(IMPORT+'/punches', json=body | {'time_context_token': beijing['time_context_token']})
    assert denied.status_code == 409 and denied.json()['code'] == 'IMPORT_TIME_CONTEXT_CHANGED'
    assert await read_punches(s, s.eid) == []

    # 北京 16:30 为 UTC 08:30，在同一归属日换算为洛杉矶当地 01:30。
    records = [row(s, 'beijing', source_time='2026-11-01 16:30')]
    checked = await precheck(s, records)
    saved = await s.writer.post(IMPORT+'/punches', json=batch(s, 'context-changes', records)
                                | {'time_context_token': checked['time_context_token']})
    assert saved.status_code == 200 and saved.json()['success_rows'] == 1
    card, = await read_punches(s, s.eid)
    assert card.work_date == date.fromisoformat(FALL) and card.punch_minute == 90
    assert card.occurred_at == datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc)
    assert card.source_utc_offset_minutes == 480 and card.local_timezone == 'America/Los_Angeles'
    assert card.source_time_policy_id == new_policy and card.group_timezone_history_id == new_history


@pytest.mark.asyncio
async def test_legacy_batch_replay_is_unchanged_after_time_setting_and_new_overseas_row_requires_setting(small_import):
    s = small_import
    missing_config = await precheck(s, [row(s, 'new-overseas', punch_minute='09:00')])
    assert missing_config['failed_rows'] == 1 and '设置这个打卡来源' in missing_config['errors'][0]['message']
    body = batch(s, 'legacy-before-registration', [row(s, 'historical', '2026-02-01', punch_minute='09:00')])
    first = await s.writer.post(IMPORT+'/punches', json=body)
    assert first.status_code == 200 and first.json()['success_rows'] == 1
    card, = await read_punches(s, s.eid)
    async with s.factory() as db:
        registered = await db.get(AttendanceImportBatch, card.import_batch_id)
        assert registered.request_hash == canonical_hash(body)
    await save_mode(s.writer, s.source, 'employee_local')
    replayed = await s.reader.post(IMPORT+'/punches', json=body)
    assert replayed.status_code == 200 and replayed.json()['duplicate_rows'] == 1
    assert replayed.json()['batch_no'] == first.json()['batch_no']
    same_card, = await read_punches(s, s.eid)
    assert same_card.id == card.id and same_card.content_hash == card.content_hash and same_card.punch_minute == 540
    assert all(getattr(same_card, field) is None for field in ('occurred_at', 'source_time_raw', 'source_time_policy_id',
                                                             'group_timezone_history_id', 'source_utc_offset_minutes', 'local_timezone'))


@pytest.mark.asyncio
async def test_small_import_lock_preserves_original_punch_after_time_precheck(small_import):
    s = small_import
    await save_mode(s.writer, s.source, 'explicit_offset')
    original = [row(s, 'original', source_time='2026-11-01T09:00-05:00')]
    ready = await precheck(s, original)
    good = await s.writer.post(IMPORT+'/punches', json=batch(s, 'original', original) | {'time_context_token': ready['time_context_token']})
    assert good.status_code == 200
    requested = [row(s, 'locked-attempt', source_time='2026-11-01T10:00-05:00')]
    preview = await precheck(s, requested)
    async with s.factory.begin() as db:
        day = date.fromisoformat(FALL)
        lock = AttendanceLock(name=s.source, start_date=day, end_date=day, employee_ids=[s.eid],
                              created_by=s.aid, reason='合成锁定')
        db.add(lock)
        await db.flush()
        db.add(AttendanceLockEvent(lock_id=lock.id, action='locked', actor_id=s.aid, reason='合成锁定'))
    denied = await s.writer.post(IMPORT+'/punches', json=batch(s, 'locked-attempt', requested)
                                 | {'time_context_token': preview['time_context_token']})
    assert denied.status_code == 409 and denied.json()['code'] == 'ATTENDANCE_PERIOD_LOCKED'
    unchanged, = await read_punches(s, s.eid)
    assert unchanged.external_id == 'original' and unchanged.occurred_at == datetime(2026, 11, 1, 14, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_signed_offset_import_uses_event_time_and_reserves_device_source(stream, monkeypatch):
    x = stream
    s = x.s
    monkeypatch.setattr(punch_source_time, 'get_settings', lambda: x.settings)
    admin, login = await s.login(is_admin=True)
    assert login.status_code == 200
    async with s.factory.begin() as db:
        group = AttendanceGroup(name='合成设备时区', timezone='America/New_York')
        db.add(group)
        await db.flush()
        group_id = group.id
        history_id = await history(db, x.eid, group_id, s.aid)
    try:
        policy = await save_mode(admin, x.a, 'explicit_offset')
        data = x.payload()
        record = data['records'][0]
        record['work_date'] = '2026-10-31'
        record['source_time'] = '2026-11-01T01:30:00-05:00'
        record.pop('punch_minute')
        signed = await x.send(data)
        assert signed.status_code == 200 and signed.json()['success_rows'] == 1
        card, = await read_punches(s, x.eid)
        assert card.occurred_at == datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)
        assert card.work_date == date(2026, 10, 31) and card.punch_minute == 1530
        assert card.source_time_policy_id == policy and card.group_timezone_history_id == history_id
        async with s.factory() as db:
            receipt = await db.get(AttendanceImportBatch, card.import_batch_id)
            assert receipt.authenticated_device is True
        del x.settings.ATTENDANCE_IMPORT_CLIENT_KEYS[x.a]
        denied = await admin.post(IMPORT+'/precheck', json=dict(source_system=x.a, records=[record]))
        assert denied.status_code == 403 and denied.json()['code'] == 'IMPORT_SOURCE_RESERVED'
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == x.eid))
            await db.execute(delete(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == x.a))
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(AttendanceGroupTimezoneHistory.employee_id == x.eid))
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == group_id))
