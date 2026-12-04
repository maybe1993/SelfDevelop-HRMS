from datetime import date

import pytest
from sqlalchemy import delete, select

from app.models.attendance import DailyAttendance
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from tests.test_daily_timezone_http import accounts, timezone_daily
from tests.test_daily_timezone_leave_http import timezone_leave

LOCKS = '/api/v1/attendance/settings/period-locks'


@pytest.mark.asyncio
@pytest.mark.parametrize('day,punches,minutes,absent', [
    (date(2026, 3, 8), [('punch_in','2026-03-08T00:00:00-05:00'), ('punch_out','2026-03-08T08:00:00-04:00')], 420, 0),
    (date(2026, 11, 1), [('punch_in','2026-11-01T00:00:00-04:00'), ('punch_out','2026-11-01T08:00:00-05:00')], 540, 0),
    (date(2026, 3, 8), [('punch_out','2026-03-08T08:00:00-04:00')], 0, 480),
])
async def test_lock_uses_local_shift_and_preserves_actual_elapsed(timezone_daily, day, punches, minutes, absent):
    s = timezone_daily
    await s.prepare(day, 'clock_change', punches)
    assert (await s.run(day)).status_code == 200
    employee = s.ids[0]
    body = dict(employee_ids=[employee], start_date=str(day), end_date=str(day))
    response = await s.client.post(LOCKS+'/preview', json=body)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review['complete'], review
    entry, = review['rows']
    assert (entry['scheduled_minutes'], entry['actual_minutes'], entry['projected_absent_minutes']) == (480, minutes, absent)
    response = await s.client.post(LOCKS, json=dict(body, name='海外考勤核对', reason='核实当地班表和出勤',
                                                    preview_token=review['preview_token']))
    assert response.status_code == 201, response.text
    lock_id = response.json()['id']
    try:
        async with s.factory() as db:
            row = await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == employee,
                                                                 DailyAttendance.work_date == day))
            assert row.actual_minutes == row.closing_result['actual_minutes'] == minutes
            assert row.closing_result['absent_minutes'] == absent
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == lock_id))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id == lock_id))


def test_source_check_preserves_old_punch_and_detects_even_partial_time_details():
    from app.models.attendance import PunchRecord
    from app.services.public_attendance_context import PUNCH_TIME_COLUMNS, row_values

    card = PunchRecord(id=7, employee_id=11)
    original = row_values(card)
    assert original['id'] == 7
    assert original.keys() == {c.name for c in PunchRecord.__table__.columns} - {
        'created_at', 'updated_at', 'occurred_at', 'source_time_raw', 'source_time_policy_id',
        'group_timezone_history_id', 'source_utc_offset_minutes', 'local_timezone',
    }
    card.source_utc_offset_minutes = 0
    updated = row_values(card)
    assert updated['source_utc_offset_minutes'] == 0
    assert {k: v for k, v in updated.items() if k not in PUNCH_TIME_COLUMNS} == original


@pytest.mark.asyncio
async def test_missing_punch_after_approved_local_leave_counts_only_remaining_shift(timezone_leave):
    day = date(2026, 3, 8)
    s = timezone_leave
    await s.prepare(day, 'clock_change', [('punch_out', '2026-03-08T08:00:00-04:00')])
    await s.approve_time_leave(day, day, '00:00', day, '04:00', '0.5')
    body = dict(employee_ids=[s.ids[0]], start_date=str(day), end_date=str(day))
    calculated = await s.leave_owner.post('/api/v1/attendance/calculate', json=dict(body, use_schedule=True))
    assert calculated.status_code == 200, calculated.text
    response = await s.leave_owner.post(LOCKS + '/preview', json=body)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review['complete'], review
    row, = review['rows']
    assert (row['scheduled_minutes'], row['deducted_leave_minutes'], row['actual_minutes'],
            row['projected_absent_minutes']) == (480, 240, 0, 240)
