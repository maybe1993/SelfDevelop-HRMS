"""纯函数：昼夜班、休息及重复请假精确分钟数。"""
from datetime import date,timedelta
import pytest
from app.services.leave_work_minutes import LeaveInterval,leave_minutes_for_shift,split_work_break
from app.services.attendance_rules import Shift,ShiftSegment,PunchRule,PunchRecord,compute_attendance
DAY=date(2026,10,20)
def interval(a,b,offset=0):return LeaveInterval(DAY+timedelta(days=offset),DAY+timedelta(days=offset),a,b)
@pytest.mark.parametrize('leaves,expected',[
 ([interval(0,1440)],480),([interval(720,780)],0),
 ([interval(540,660),interval(600,840)],240),([interval(600,840),interval(540,660)],240),
 ([interval(0,1440)]*2,480),([interval(0,1440,1)],0),
])
def test_day_work_intersection(leaves,expected):
 shift=Shift('D','白班',tuple(split_work_break(540,1080,720,780)))
 assert leave_minutes_for_shift(DAY,shift,leaves)==expected
@pytest.mark.parametrize('leaves,expected',[
 ([interval(0,1440)],120),([interval(0,1440,1)],360),
 ([LeaveInterval(DAY,DAY+timedelta(days=1),0,1440)],480),
 ([interval(120,180,1)],0),
])
def test_night_leave_dates(leaves,expected):
 shift=Shift('N','夜班',tuple(split_work_break(1320,420,120,180)))
 assert shift.work_minutes==480
 assert leave_minutes_for_shift(DAY,shift,leaves)==expected
@pytest.mark.parametrize('out',[420,1860])
def test_night_punch_with_break_unchanged_time_representation(out):
 shift=Shift('N','夜班',tuple(split_work_break(1320,420,120,180)))
 r=compute_attendance(work_date=DAY,shift=shift,punch=PunchRecord(DAY,1320,out),rule=PunchRule())
 assert r.standard_minutes==r.actual_minutes==480 and r.early_minutes==r.late_minutes==0

def test_multisegment_and_overlapping_work_not_double_counted():
 shift=Shift('M','分段', (ShiftSegment(1320,120),ShiftSegment(180,420),ShiftSegment(120,180,'rest')))
 assert leave_minutes_for_shift(DAY,shift,[LeaveInterval(DAY,DAY+timedelta(days=1),0,1440)])==480
 shift=Shift('D','重叠段',(ShiftSegment(540,780),ShiftSegment(720,1080),ShiftSegment(720,780,'rest')))
 assert leave_minutes_for_shift(DAY,shift,[interval(0,1440)])==480


def test_every_employee_day_requires_explicit_active_schedule():
 from app.services.scheduling import required_schedule_gaps
 next_day=DAY+timedelta(days=1)
 assert required_schedule_gaps([1,2],[DAY,next_day],{(1,DAY):10,(1,next_day):20,(2,DAY):99},{10,20})==[(2,DAY),(2,next_day)]
