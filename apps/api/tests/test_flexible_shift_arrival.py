from datetime import date

import pytest

from app.services.attendance_rules import PunchRecord, PunchRule, compute_attendance
from app.services.leave_work_minutes import work_intervals
from app.services.shift_definition import shift_from_row
from app.services.attendance_rules import flexible_shift
from tests.test_shift_definition import row, basis, expanded, sample  # noqa: F401

DAY = date(2026, 11, 30)


@pytest.mark.parametrize('arrival,departure,late,early,minutes', [
    (540,1080,0,0,480), (570,1110,0,0,480), (600,1140,0,0,480),
    (630,1170,30,0,480), (630,1140,30,30,450),
    (570,1080,0,30,450), (540,None,0,0,0),
    (780,1260,180,0,480), (570,720,0,390,150),
])
def test_actual_arrival_moves_finish_but_keeps_lunch(arrival, departure, late, early, minutes):
    shift = shift_from_row(row(shift_kind='flexible', flexible_minutes=60))
    result = compute_attendance(work_date=DAY,shift=shift,punch=PunchRecord(DAY,arrival,departure),rule=PunchRule())
    assert (result.late_minutes,result.early_minutes,result.actual_minutes)==(late,early,minutes)
    assert result.standard_minutes==480
    assert result.workday_ot_minutes==0
    assert result.missing_punch==(departure is None)


def test_fixed_lunch_is_still_excluded_after_half_hour_delay():
    shift = shift_from_row(row(shift_kind='flexible', flexible_minutes=60))
    assert work_intervals(flexible_shift(shift,570))==[(570,720),(780,1110)]



@pytest.mark.asyncio
async def test_saved_flexible_shift_is_used_in_daily_recalculation(basis):
    from sqlalchemy import select
    from uuid import uuid4
    from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord as DevicePunch
    s = basis
    shift = await s.db.get(AttendanceShift,s.shiftid)
    body = dict(code=shift.code,name=shift.name,shift_kind='flexible',flexible_minutes=60,
                start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780)
    reply = await s.client.put(f'/api/v1/attendance/shifts/{s.shiftid}',json=body)
    assert reply.status_code==200, reply.text
    day=date(2026,10,23)
    for side,minute in [('punch_in',630),('punch_out',1170)]:
        s.db.add(DevicePunch(employee_id=s.eid,work_date=day,punch_type=side,punch_minute=minute,
                             source_system='csv',external_id=uuid4().hex,content_hash='a'*64))
    await s.db.commit()
    for _ in range(2):
        reply=await s.recalc(str(day),str(day))
        assert reply.status_code==200,reply.text
        record=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,
            DailyAttendance.work_date==day).execution_options(populate_existing=True))
        assert (record.actual_minutes,record.standard_minutes,record.late_minutes,record.early_leave_minutes)==(480,480,30,0)
        assert not record.is_missing_punch and record.workday_ot_minutes==0
