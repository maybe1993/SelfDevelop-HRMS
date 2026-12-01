"""顺延后的班内时间不能因已有加班审批而重复计入加班。"""
from sqlalchemy import select
import pytest

from app.models.attendance import AttendanceShift, PunchRecord
from tests.test_day_policies import approved, basis, expanded, sample, prepare, day, D


@pytest.mark.asyncio
async def test_approved_overtime_starts_after_shifted_finish(approved):
    s = approved
    shift = await s.db.get(AttendanceShift, s.shiftid)
    shift.shift_kind, shift.flexible_minutes = 'flexible', 60
    shift.start_minute, shift.end_minute = 540, 1080
    shift.break_start_minute, shift.break_end_minute = 720, 780
    cards = (await s.db.scalars(select(PunchRecord).where(PunchRecord.employee_id==s.eid,
        PunchRecord.work_date==D))).all()
    for card in cards:
        card.punch_minute = 630 if card.punch_type=='punch_in' else 1230
    await s.db.commit()
    await prepare(s)
    await s.create('18:00','20:30','2.5')
    response = await s.recalc(str(D), str(D))
    assert response.status_code==200, response.text
    actual = await day(s)
    assert (actual.late_minutes,actual.early_leave_minutes)==(30,0)
    assert actual.overtime_basis['accepted_intervals']==[[1170,1230]]
    assert (actual.overtime_basis['raw_minutes'], actual.workday_ot_minutes)==(60,60)

