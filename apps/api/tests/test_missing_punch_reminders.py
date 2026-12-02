"""在隔离数据库核对排班、打卡归属、锁定和员工本人收件。"""
import asyncio
from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.employee_reminder import EmployeeReminder
from app.services import day_policies, day_policy_rules
from app.services.missing_punch_reminders import check_batch, process_due_missing_punches
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_employee_reminders import inbox
from tests.test_insurance_piecework_visibility import role_login

ONE_DAY = timedelta(days=1)
DAY = date(2041, 11, 29)


async def shift(db, kind='fixed', start=540, end=1080, required=True):
    row = AttendanceShift(code=uuid4().hex, name='提醒演示班次', shift_kind=kind, start_minute=start,
                          end_minute=end, punch_required=required)
    db.add(row)
    await db.flush()
    return row.id


def schedule(db, eid, day, sid):
    db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=sid))


def punch(db, eid, day, minute, side):
    db.add(PunchRecord(employee_id=eid, work_date=day, punch_minute=minute, punch_type=side,
                       external_id=uuid4().hex, content_hash='1'*64))


async def receipts(db, eid):
    return (await db.scalars(select(EmployeeReminder).where(
        EmployeeReminder.employee_id == eid, EmployeeReminder.kind == 'missing_punch'))).all()


@pytest.mark.asyncio
@pytest.mark.parametrize('case,expected', [('no_cards', 1), ('one_card', 1), ('completed', 0),
                                          ('locked', 0), ('optional', 0), ('rest', 0)])
async def test_only_missing_employee_gets_one_reminder(contract_directory_reads, case, expected):
    s = contract_directory_reads
    eid, other = s.cd_people
    async with s.factory() as db:
        sid = await shift(db, kind='rest' if case == 'rest' else 'fixed', required=case != 'optional')
        schedule(db, eid, DAY, sid)
        if case in ('one_card', 'completed'):
            punch(db, eid, DAY, 540, 'punch_in')
        if case == 'completed':
            punch(db, eid, DAY, 1080, 'punch_out')
        if case == 'locked':
            lock = AttendanceLock(name='演示已锁定', start_date=DAY, end_date=DAY, employee_ids=[eid],
                                  created_by=s.uid, reason='保留核对结果')
            db.add(lock); await db.flush()
            db.add(AttendanceLockEvent(lock_id=lock.id, actor_id=s.uid, action='locked', reason='已核对'))
        await db.flush()
        assert (await check_batch(db, DAY + ONE_DAY, 0))[1:] == (expected, 0)
        assert (await check_batch(db, DAY + ONE_DAY, 0))[1] == 0
        saved = await receipts(db, eid)
        assert len(saved) == expected
        if saved:
            assert saved[0].source_key == DAY.isoformat() and saved[0].remind_on == DAY + ONE_DAY
        assert await receipts(db, other) == []
        assert not await db.scalar(select(DailyAttendance.id).where(DailyAttendance.employee_id == eid))


@pytest.mark.asyncio
@pytest.mark.parametrize('actual_out_only', [False, True])
async def test_night_uses_actual_end_date_and_needs_explicit_ownership(contract_directory_reads, actual_out_only):
    s = contract_directory_reads
    eid = s.cd_people[0]
    async with s.factory() as db:
        night = await shift(db, kind='free') if actual_out_only else await shift(db, start=1320, end=360)
        rest = await shift(db, kind='rest')
        schedule(db, eid, DAY - ONE_DAY, rest); schedule(db, eid, DAY, night)
        schedule(db, eid, DAY + ONE_DAY, rest)
        if actual_out_only:
            punch(db, eid, DAY, 1740, 'punch_out')
        else:
            punch(db, eid, DAY, 1320, 'punch_in')
        await db.flush()
        assert (await check_batch(db, DAY + ONE_DAY, 0))[1:] == (0, 0)
        assert (await check_batch(db, DAY + 2*ONE_DAY, 0))[1:] == (0, 1)
        for scene, method in [('schedule', 'schedule_day'), ('punch', 'provided_work_date')]:
            policy = dict(day_policy_rules.DEFAULTS, name='夜班按排班日核对', scenario=scene,
                          method=method, scope_type='employee', scope_values=[eid])
            version = await day_policies.save(db, plan_id=None, value=policy, start=DAY, end=DAY, actor=s.uid)
            await day_policies.action(db, version_id=version.id, kind='enabled',
                                     checksum=version.digest, expected=0, actor=s.uid)
        assert (await check_batch(db, DAY + 2*ONE_DAY, 0))[1:] == (1, 0)
        item, = await receipts(db, eid)
        assert item.remind_on == DAY + 2*ONE_DAY and item.source_key == DAY.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize('start_with_app', [True, False])
async def test_worker_restart_and_employee_readback(contract_directory_reads, monkeypatch, start_with_app):
    s = contract_directory_reads
    eid = s.cd_people[0]
    day = DAY + timedelta(days=8)
    reader = await role_login(s, ['portal:access'], {})
    async with s.factory.begin() as db:
        sid = await shift(db)
        schedule(db, eid, day, sid)
        punch(db, eid, day, 1080, 'punch_out')
    try:
        due = day + ONE_DAY
        if start_with_app:
            from app.main import app
            from app.services import missing_punch_reminders, personnel_effect_clock
            monkeypatch.setattr(missing_punch_reminders, 'shanghai_today', lambda: due)
            monkeypatch.setattr(personnel_effect_clock, 'get_sessionmaker', lambda: s.factory)
            async with app.router.lifespan_context(app):
                async with asyncio.timeout(90):
                    while True:
                        async with s.factory() as db:
                            if await receipts(db, eid):
                                break
                        await asyncio.sleep(0.1)
        await asyncio.gather(*(process_due_missing_punches(s.factory, today=due) for _ in range(2)))
        await process_due_missing_punches(s.factory, today=due)
        items = [r for r in await inbox(reader) if r['kind'] == 'missing_punch']
        assert len(items) == 1 and items[0]['remind_on'] == due.isoformat()
        assert '申请补卡' in items[0]['message']
        url = f"/api/v1/my/reminders/{items[0]['id']}/read"
        assert (await reader.post(url)).status_code == 200
        assert (await inbox(reader))[0]['read_at'] is not None
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id == sid))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == sid))
            await db.execute(text('DELETE FROM missing_punch_reminder_scan WHERE scan_date=:day'),
                             {'day': day + ONE_DAY})
