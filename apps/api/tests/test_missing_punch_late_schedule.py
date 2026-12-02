"""当日首轮检查后，HR 通过排班页面使用的接口补录昨日排班。"""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import delete, text

from app.models.attendance import AttendanceShift, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.services import missing_punch_reminders as reminders
from tests.test_employee_reminders import inbox
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login
from tests.test_missing_punch_reminders import DAY, ONE_DAY, punch, receipts, shift


async def assign(hr, employee, day, sid):
    reply = await hr.post('/api/v1/attendance/schedule/assign', json={'items': [
        {'employee_id': employee, 'work_date': day.isoformat(), 'shift_id': sid}]})
    assert reply.status_code == 200 and reply.json()['count'] == 1, reply.text


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['missing', 'complete', 'locked'])
async def test_new_schedule_after_finished_scan(contract_directory_reads, monkeypatch, state):
    s = contract_directory_reads
    employee, previous = s.cd_people
    hr = await role_login(s, ['attendance:write', 'portal:access'], {})
    day = DAY + timedelta(days=17)
    today = day + ONE_DAY
    async with s.factory.begin() as db:
        sid = await shift(db)
    lock_id = None
    try:
        await assign(hr, previous, day, sid)
        await reminders.process_due_missing_punches(s.factory, today=today)
        async with s.factory() as db:
            assert len(await receipts(db, previous)) == 1
            assert await db.scalar(text('SELECT finished FROM missing_punch_reminder_scan WHERE scan_date=:today'),
                                   {'today': today}) is True
        await assign(hr, employee, day, sid)
        if state == 'complete':
            async with s.factory.begin() as db:
                punch(db, employee, day, 540, 'punch_in')
                punch(db, employee, day, 1080, 'punch_out')
        if state == 'locked':
            async with s.factory.begin() as db:
                lock = AttendanceLock(name='演示锁定补排班人员', start_date=day, end_date=day,
                                      employee_ids=[employee], created_by=s.uid, reason='管理员已复核')
                db.add(lock)
                await db.flush()
                lock_id = lock.id
                db.add(AttendanceLockEvent(lock_id=lock_id, actor_id=s.uid, action='locked', reason='已复核'))

        checked = []
        original = reminders.day_result
        async def observe(db, person, work_day):
            checked.append((person.id, work_day))
            return await original(db, person, work_day)
        monkeypatch.setattr(reminders, 'day_result', observe)
        await asyncio.gather(*(reminders.process_due_missing_punches(s.factory, today=today) for _ in range(2)))
        await reminders.process_due_missing_punches(s.factory, today=today)
        records = [row for row in await inbox(hr) if row['kind'] == 'missing_punch']
        if state == 'missing':
            assert len(records) == 1, '当天新增且仍缺卡的排班应提醒本人一次'
            assert records[0]['remind_on'] == today.isoformat()
        else:
            assert records == []
        assert checked == ([] if state == 'locked' else [(employee, day)])
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id == sid))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == sid))
            if lock_id is not None:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == lock_id))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == lock_id))
            await db.execute(text('DELETE FROM missing_punch_reminder_scan WHERE scan_date=:day'), {'day': today})


@pytest.mark.asyncio
async def test_legacy_finished_cursor_recovers_late_schedule_on_app_restart(contract_directory_reads, monkeypatch):
    from app.main import app
    from app.services import personnel_effect_clock

    s = contract_directory_reads
    employee, previous = s.cd_people
    hr = await role_login(s, ['attendance:write', 'portal:access'], {})
    day = DAY + timedelta(days=22)
    today = day + ONE_DAY
    async with s.factory.begin() as db:
        sid = await shift(db)
    try:
        await assign(hr, previous, day, sid)
        await reminders.process_due_missing_punches(s.factory, today=today)
        async with s.factory.begin() as db:
            # 旧程序结束当天检查时保存的格式，只保留“已完成”。
            await db.execute(text('UPDATE missing_punch_reminder_scan SET last_id=0 WHERE scan_date=:today'),
                             {'today': today})
        await assign(hr, employee, day, sid)
        monkeypatch.setattr(personnel_effect_clock, 'get_sessionmaker', lambda: s.factory)
        monkeypatch.setattr(reminders, 'shanghai_today', lambda: today)
        async with app.router.lifespan_context(app):
            async with asyncio.timeout(60):
                while True:
                    async with s.factory() as db:
                        if await receipts(db, employee):
                            break
                    await asyncio.sleep(0.1)
        await reminders.process_due_missing_punches(s.factory, today=today)
        async with s.factory() as db:
            assert len(await receipts(db, employee)) == len(await receipts(db, previous)) == 1
            assert await db.scalar(text('SELECT last_id FROM missing_punch_reminder_scan WHERE scan_date=:today'),
                                   {'today': today}) > 0
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id == sid))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == sid))
            await db.execute(text('DELETE FROM missing_punch_reminder_scan WHERE scan_date=:today'), {'today': today})


@pytest.mark.asyncio
async def test_new_schedule_checked_while_overnight_ownership_waits_for_retry(contract_directory_reads, monkeypatch):
    s = contract_directory_reads
    employee, previous = s.cd_people
    hr = await role_login(s, ['attendance:write', 'portal:access'], {})
    day = DAY + timedelta(days=26)
    today = day + ONE_DAY
    async with s.factory.begin() as db:
        regular = await shift(db)
        night = await shift(db, start=1320, end=360)
        rest = await shift(db, kind='rest')
    try:
        await assign(hr, previous, day - 2*ONE_DAY, rest)
        await assign(hr, previous, day - ONE_DAY, night)
        await assign(hr, previous, day, rest)
        await reminders.process_due_missing_punches(s.factory, today=today)
        async with s.factory() as db:
            retry = await db.scalar(text('SELECT retry_at FROM missing_punch_reminder_scan WHERE scan_date=:date'),
                                    {'date': today})
            assert retry and not await receipts(db, previous)
        await assign(hr, employee, day, regular)
        await reminders.process_due_missing_punches(s.factory, today=today)
        assert len(await inbox(hr)) == 1
        async with s.factory() as db:
            stored = (await db.execute(text('SELECT finished,retry_at FROM missing_punch_reminder_scan WHERE scan_date=:date'),
                                       {'date': today})).one()
            assert stored.finished and stored.retry_at == retry
        called = []
        original = reminders.day_result
        async def observe(db, person, work_day):
            called.append(person.id)
            return await original(db, person, work_day)
        monkeypatch.setattr(reminders, 'day_result', observe)
        await reminders.process_due_missing_punches(s.factory, today=today)
        assert called == []
        async with s.factory.begin() as db:
            await db.execute(text("UPDATE missing_punch_reminder_scan SET retry_at=now()-interval '1 minute' WHERE scan_date=:date"),
                             {'date': today})
        await reminders.process_due_missing_punches(s.factory, today=today)
        assert previous in called
        assert len(await inbox(hr)) == 1
    finally:
        ids = [regular, night, rest]
        async with s.factory.begin() as db:
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id.in_(ids)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(ids)))
            await db.execute(text('DELETE FROM missing_punch_reminder_scan WHERE scan_date=:day'), {'day': today})
