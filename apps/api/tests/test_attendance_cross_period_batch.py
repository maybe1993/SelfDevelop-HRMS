"""跨月跨年多人批量重算：整人跳过锁定，缺排班不部分写入。

只使用服务器隔离库中的合成员工；继承夹具的外层事务清理全部资料。
本文件不验证工资、角色真实登录或 Safari，不能代替这些验收。
"""
from copy import deepcopy
from datetime import date

import pytest
from sqlalchemy import delete, select

from app.models.attendance import DailyAttendance, PunchRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLockEvent
from tests.test_attendance_locks import locks, basis, expanded, sample, BASE
from tests.test_attendance_inputs import own_month_only

START = date(2026, 12, 31)
END = date(2027, 1, 1)
DAYS = [START, END]


async def calculate(s):
    return await s.client.post('/api/v1/attendance/calculate', json=dict(
        employee_ids=[s.eid, s.other], start_date=str(START), end_date=str(END), use_schedule=True))


async def snapshot(s):
    rows = (await s.db.scalars(select(DailyAttendance).where(
        DailyAttendance.employee_id.in_([s.eid, s.other]), DailyAttendance.work_date.between(START, END)
    ).order_by(DailyAttendance.employee_id, DailyAttendance.work_date)
      .execution_options(populate_existing=True))).all()
    return {(row.employee_id, row.work_date): deepcopy({c.name: getattr(row, c.name)
            for c in DailyAttendance.__table__.columns}) for row in rows}


async def lock_history(s, lock_id):
    rows = (await s.db.scalars(select(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == lock_id)
        .order_by(AttendanceLockEvent.id).execution_options(populate_existing=True))).all()
    return [deepcopy({c.name: getattr(row, c.name) for c in AttendanceLockEvent.__table__.columns}) for row in rows]


async def prepare_two_people(s):
    await own_month_only(s)
    for eid in [s.eid, s.other]:
        for day in DAYS:
            s.db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=s.shiftid))
            for side, minute in [('punch_in', 540), ('punch_out', 1080)]:
                s.db.add(PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                    source_system='csv', external_id=f'cross-period-{eid}-{day}-{side}', content_hash='d' * 64))
    await s.db.commit()
    response = await calculate(s)
    assert response.status_code == 200, response.text
    assert response.json()['computed_days'] == 4
    rows = (await s.db.scalars(select(DailyAttendance).where(
        DailyAttendance.employee_id.in_([s.eid, s.other]), DailyAttendance.work_date.between(START, END)))).all()
    assert len(rows) == 4
    # 两位员工均留存与原打卡不同的旧结果，便于识别误覆盖及部分保存。
    for row in rows:
        row.actual_minutes = (137 if row.work_date == START else 211) if row.employee_id == s.eid else 17
        row.late_minutes = 9 if row.employee_id == s.eid else 3
        row.exceptions = 'manual_cross_period' if row.employee_id == s.eid else 'pending_cross_period_recalculation'
    await s.db.commit()


@pytest.mark.asyncio
async def test_cross_year_partial_lock_skips_entire_employee_but_recalculates_other_person(locks):
    s = locks
    await prepare_two_people(s)
    lock = await s.create_lock(str(START), str(START))
    before = await snapshot(s)
    history = await lock_history(s, lock['id'])
    # 已锁员工不应因缺排班挡住其他人，也不能改写该员工本批未锁的次年日期。
    await s.db.execute(delete(ShiftSchedule).where(
        ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date.between(START, END)))
    await s.db.commit()
    for _ in range(2):
        response = await calculate(s)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['computed_days'] == result['scheduled_employees_days'] == 2
        assert result['start_date'] == str(START) and result['end_date'] == str(END)
        assert [r['employee_id'] for r in result['skipped_locked_employees']] == [s.eid]
        assert result['skipped_locked_employees'][0]['locked_periods'] == [dict(
            start_date=str(START), end_date=str(START), reason='该期间已锁定，保留原考勤结果')]
        after = await snapshot(s)
        for day in DAYS:
            assert after[(s.eid, day)] == before[(s.eid, day)]
            assert after[(s.other, day)]['actual_minutes'] == 480
            assert after[(s.other, day)]['late_minutes'] == 0
            assert not after[(s.other, day)]['is_missing_punch']
        assert await lock_history(s, lock['id']) == history
    # 只在有原因解锁并补齐排班后，该员工原手工结果才允许被本次重算替换。
    response = await s.client.post(f"{BASE}/{lock['id']}/unlock", json=dict(
        expected_event_id=lock['event_id'], reason='核对后明确恢复跨年两天重算'))
    assert response.status_code == 200, response.text
    s.db.add_all([ShiftSchedule(employee_id=s.eid, work_date=day, shift_id=s.shiftid) for day in DAYS])
    await s.db.commit()
    response = await calculate(s)
    assert response.status_code == 200, response.text
    assert response.json()['computed_days'] == 4 and response.json()['skipped_locked_employees'] == []
    after = await snapshot(s)
    assert all(after[(s.eid, day)]['actual_minutes'] == 480 for day in DAYS)


@pytest.mark.asyncio
async def test_cross_year_missing_schedule_refuses_whole_unlocked_batch_without_touching_any_old_result(locks):
    s = locks
    await prepare_two_people(s)
    lock = await s.create_lock(str(START), str(START))
    await s.db.execute(delete(ShiftSchedule).where(
        ShiftSchedule.employee_id == s.other, ShiftSchedule.work_date == END))
    await s.db.commit()
    before = await snapshot(s)
    history = await lock_history(s, lock['id'])
    response = await calculate(s)
    assert response.status_code == 404, response.text
    assert str(END) in response.json()['message'] and '本次未重算' in response.json()['message']
    assert await snapshot(s) == before
    assert await lock_history(s, lock['id']) == history
    # 补齐缺少的日期后重试，其他员工按整批正常重算，锁定员工跨年两天仍完整保留。
    s.db.add(ShiftSchedule(employee_id=s.other, work_date=END, shift_id=s.shiftid))
    await s.db.commit()
    response = await calculate(s)
    assert response.status_code == 200, response.text
    assert response.json()['computed_days'] == 2
    after = await snapshot(s)
    for day in DAYS:
        assert after[(s.eid, day)] == before[(s.eid, day)]
        assert after[(s.other, day)]['actual_minutes'] == 480
        assert after[(s.other, day)]['late_minutes'] == 0
    assert await lock_history(s, lock['id']) == history
