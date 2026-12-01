"""普通月末多人分批核对：只解锁甲，不改乙已锁定的旧结果。

只准备正常业务回归；沿用隔离事务及已有考勤身份夹具，不是登录或权限专项。
"""
from copy import deepcopy
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import DailyAttendance, PunchRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.payroll import (
    PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, TaxLedger,
)
from tests.test_attendance_locks import BASE, basis, expanded, locks, sample  # noqa: F401

START, END = date(2026, 11, 30), date(2026, 12, 1)
DAYS = (START, END)


async def _rows(db, model, condition):
    rows = (await db.scalars(select(model).where(condition).order_by(model.id)
                            .execution_options(populate_existing=True))).all()
    return [deepcopy({column.name: getattr(row, column.name) for column in model.__table__.columns})
            for row in rows]


async def _daily(db, ids):
    rows = await _rows(db, DailyAttendance, DailyAttendance.employee_id.in_(ids)
                       & DailyAttendance.work_date.between(START, END))
    return {(row['employee_id'], row['work_date']): row for row in rows}


async def _financial(db, ids, scheme_id):
    details = select(PayrollDetail.id).where(PayrollDetail.employee_id.in_(ids))
    conditions = (
        (PayrollTask, PayrollTask.scheme_id == scheme_id),
        (PayrollDetail, PayrollDetail.employee_id.in_(ids)),
        (PayrollDetailItem, PayrollDetailItem.detail_id.in_(details)),
        (PayrollAdjustment, PayrollAdjustment.detail_id.in_(details)),
        (PayslipIssue, PayslipIssue.employee_id.in_(ids)),
        (TaxLedger, TaxLedger.employee_id.in_(ids)),
    )
    return {model.__tablename__: await _rows(db, model, condition) for model, condition in conditions}


async def _calculate(s, ids):
    return await s.client.post('/api/v1/attendance/calculate', json=dict(
        employee_ids=ids, start_date=str(START), end_date=str(END), use_schedule=True))


@pytest.mark.asyncio
async def test_cross_month_unlocking_one_person_keeps_other_manual_results_and_old_payroll(locks, sample):
    s = locks
    first, second, third = s.eid, s.other, sample.people[1].id
    ids = [first, second, third]
    assert len(set(ids)) == 3
    for eid in ids:
        for day in DAYS:
            s.db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=s.shiftid))
            for side, minute in [('punch_in', 540), ('punch_out', 1080)]:
                s.db.add(PunchRecord(employee_id=eid, work_date=day, punch_type=side,
                    punch_minute=minute, source_system='csv',
                    external_id=f'selective-month-{eid}-{day}-{side}', content_hash='c' * 64))
    await s.db.commit()
    initial = await _calculate(s, ids)
    assert initial.status_code == 200, initial.text
    assert initial.json()['computed_days'] == 6

    # 准备已由HR核定的不同旧值；这里直接准备资料，不冒充手工编辑页面验收。
    old_rows = (await s.db.scalars(select(DailyAttendance).where(
        DailyAttendance.employee_id.in_(ids), DailyAttendance.work_date.between(START, END)))).all()
    assert len(old_rows) == 6
    for row in old_rows:
        row.actual_minutes = 137 if row.employee_id == first else 211 if row.employee_id == second else 17
        row.late_minutes = 9
        row.exceptions = 'manual_month_end_review' if row.employee_id != third else 'awaiting_month_end_recalculation'
    await s.db.commit()
    first_lock = await s.create_lock(str(START), str(START))
    created = await s.client.post(BASE, json=dict(name='第二人月初核对-' + uuid4().hex[:12],
        start_date=str(END), end_date=str(END), employee_ids=[second], reason='乙已核对，暂不重新计算'))
    assert created.status_code == 201, created.text
    second_lock = created.json()
    try:
        before = await _daily(s.db, ids)
        finances = await _financial(s.db, ids, s.sid)
        assert finances['payroll_task'] and finances['payroll_detail']
        source_rows = {model.__tablename__: await _rows(s.db, model,
            model.employee_id.in_(ids) & model.work_date.between(START, END))
            for model in (ShiftSchedule, PunchRecord)}
        first_history = await _rows(s.db, AttendanceLockEvent, AttendanceLockEvent.lock_id == first_lock['id'])
        second_history = await _rows(s.db, AttendanceLockEvent, AttendanceLockEvent.lock_id == second_lock['id'])
        second_record = await _rows(s.db, AttendanceLock, AttendanceLock.id == second_lock['id'])

        response = await _calculate(s, ids)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['computed_days'] == result['scheduled_employees_days'] == 2
        skipped = {item['employee_id']: item['locked_periods'] for item in result['skipped_locked_employees']}
        assert skipped == {
            first: [dict(start_date=str(START), end_date=str(START), reason='该期间已锁定，保留原考勤结果')],
            second: [dict(start_date=str(END), end_date=str(END), reason='该期间已锁定，保留原考勤结果')],
        }
        after = await _daily(s.db, ids)
        for eid in (first, second):
            for day in DAYS:
                assert after[(eid, day)] == before[(eid, day)]
        assert all(after[(third, day)]['actual_minutes'] == 480 for day in DAYS)
        assert await _rows(s.db, AttendanceLockEvent, AttendanceLockEvent.lock_id == first_lock['id']) == first_history
        assert await _financial(s.db, ids, s.sid) == finances

        # HR只明确解锁甲。乙不能随同恢复重算，包括乙在本批没有锁定的11月30日。
        reason = '甲已核对完成，只恢复甲的月末两天重算'
        unlocked = await s.client.post(f"{BASE}/{first_lock['id']}/unlock", json=dict(
            expected_event_id=first_lock['event_id'], reason=reason))
        assert unlocked.status_code == 200, unlocked.text
        assert await _daily(s.db, ids) == after
        history = await _rows(s.db, AttendanceLockEvent, AttendanceLockEvent.lock_id == first_lock['id'])
        assert history[:1] == first_history and len(history) == 2
        assert history[-1]['action'] == 'unlocked' and history[-1]['reason'] == reason

        for _ in range(2):
            response = await _calculate(s, ids)
            assert response.status_code == 200, response.text
            result = response.json()
            assert result['computed_days'] == result['scheduled_employees_days'] == 4
            assert [item['employee_id'] for item in result['skipped_locked_employees']] == [second]
            after = await _daily(s.db, ids)
            for day in DAYS:
                assert after[(second, day)] == before[(second, day)]
                for eid in (first, third):
                    assert after[(eid, day)]['actual_minutes'] == 480
                    assert after[(eid, day)]['late_minutes'] == 0
                    assert not after[(eid, day)]['is_missing_punch']
            assert await _rows(s.db, AttendanceLockEvent, AttendanceLockEvent.lock_id == second_lock['id']) == second_history
            assert await _rows(s.db, AttendanceLock, AttendanceLock.id == second_lock['id']) == second_record
            assert await _financial(s.db, ids, s.sid) == finances
            for model in (ShiftSchedule, PunchRecord):
                assert await _rows(s.db, model, model.employee_id.in_(ids)
                    & model.work_date.between(START, END)) == source_rows[model.__tablename__]
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == second_lock['id']))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id == second_lock['id']))
        await s.db.commit()
