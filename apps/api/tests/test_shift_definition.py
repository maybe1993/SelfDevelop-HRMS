"""班次一致转换和整批保护；集成部分只使用服务器隔离资料。"""
from types import SimpleNamespace
from datetime import date
import pytest
from sqlalchemy import select
from app.services.shift_definition import shift_from_row
from app.services.leave_charge import shift_from_row as quota_shift
from app.services.leave_work_minutes import work_intervals,leave_minutes_for_shift,LeaveInterval
from app.services.attendance_rules import compute_attendance,PunchRecord,PunchRule
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from tests.test_attendance_freshness import basis
from app.models.attendance import DailyAttendance,ShiftSchedule,AttendanceShift,LeaveType


def row(**kw):
    data=dict(code='UNIT',name='合成班',shift_kind='fixed',flexible_minutes=0,start_day_offset=0,end_day_offset=0,
              start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,segments_json=None)
    data.update(kw);return SimpleNamespace(**data)


@pytest.mark.parametrize('end,offset',[(420,0),(420,1),(1860,0),(1860,1)])
def test_night_clock_or_absolute_end_has_one_identical_day_offset(end,offset):
    r=row(start_minute=1320,end_minute=end,end_day_offset=offset,break_start_minute=120,break_end_minute=180)
    a,b=shift_from_row(r),quota_shift(r)
    assert a==b and a.work_minutes==480
    assert work_intervals(a)==[(1320,1560),(1620,1860)]
    result=compute_attendance(work_date=date(2026,10,20),shift=a,punch=PunchRecord(date(2026,10,20),1320,1860),rule=PunchRule())
    assert result.actual_minutes==480 and result.early_minutes==result.late_minutes==0
    assert leave_minutes_for_shift(date(2026,10,20),a,[LeaveInterval(date(2026,10,21),date(2026,10,21),0,420)])==360


@pytest.mark.parametrize('segments',[
 [{'start':'09:00','end':'12:00'},{'start':'13:00','end':'18:00'}],
 [{'start':'09:00','end':'18:00'},{'start':'12:00','end':'13:00','kind':'rest'}],
])
def test_multi_segment_net_and_actual_minutes_match(segments):
    r=row(segments=segments);a=shift_from_row(r)
    assert work_intervals(a)==[(540,720),(780,1080)] and a.work_minutes==480
    result=compute_attendance(work_date=date(2026,10,20),shift=a,punch=PunchRecord(date(2026,10,20),540,1080),rule=PunchRule())
    assert result.actual_minutes==480


@pytest.mark.parametrize('changes',[
 {'shift_kind':'flexible'},{'shift_kind':'unknown'},{'flexible_minutes':10},
 {'start_day_offset':1},{'end_day_offset':-1},{'end_minute':540},
 {'break_end_minute':None},{'break_end_minute':720},{'break_start_minute':500},
 {'segments':[{'start':'09:00','end':'18:00','punch':'optional'}]},
 {'segments':[{'start':'bad','end':'18:00'}]},
 {'segments':[{'start':'09:00','end':'13:00'},{'start':'12:00','end':'18:00'}]},
 {'segments':[{'start':'09:00','end':'18:00','kind':'unknown'}]},
 {'segments_json':'broken'},
])
def test_unsupported_or_invalid_definition_is_rejected(changes):
    with pytest.raises(ValueError):shift_from_row(row(**changes))


@pytest.mark.asyncio
async def test_create_rejects_unsupported_without_writing_and_accepts_night(basis):
    s=basis
    body=dict(code='SHIFT-VALIDATE-'+str(s.eid),name='夜班校验',start_minute=1320,end_minute=1860,end_day_offset=1,break_start_minute=120,break_end_minute=180)
    bad=await s.client.post('/api/v1/attendance/shifts',json=dict(body,shift_kind='flexible'))
    assert bad.status_code==404 and '允许延后到岗' in bad.text
    r=await s.client.post('/api/v1/attendance/shifts',json=body)
    assert r.status_code==201 and r.json()['standard_minutes']==480,r.text


@pytest.mark.asyncio
async def test_legacy_unsupported_blocks_assign_cycle_and_whole_recalc_preserves_daily(basis):
    s=basis;assert (await s.recalc()).status_code==200
    before=[(r.id,r.actual_minutes,r.calculated_at,r.input_signature) for r in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
    # 模拟历史数据，不通过已加校验的新建接口写入。
    shift=await s.db.get(AttendanceShift,s.shiftid);shift.shift_kind='flexible';await s.db.commit()
    body={'items':[{'employee_id':s.eid,'work_date':'2026-10-21','shift_id':s.shiftid}]}
    assert (await s.client.post('/api/v1/attendance/schedule/assign',json=body)).status_code==404
    assert (await s.client.post('/api/v1/attendance/schedule/cycle',json={'employee_ids':[s.eid],'anchor_date':'2026-10-21','end_date':'2026-10-22','pattern':[s.shiftid]})).status_code==404
    r=await s.recalc();assert r.status_code==404,r.text
    after=[(r.id,r.actual_minutes,r.calculated_at,r.input_signature) for r in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
    assert before==after
    r=await s.client.get(f'/api/v1/attendance/records/{before[0][0]}/detail')
    assert r.status_code==200 and r.json()['record']['needs_recalculation'],r.text


@pytest.mark.asyncio
async def test_quota_service_uses_same_overnight_minutes_without_double_offset(basis):
    from app.services.leave_usage import calculate
    s=basis;shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.start_minute=1320;shift.end_minute=1860;shift.end_day_offset=1
    shift.break_start_minute=120;shift.break_end_minute=180
    key='shift-quota-'+str(s.eid)
    s.db.add(LeaveType(key=key,name='合成工作日假',count_mode='workday',min_unit='hour',allow_half_day=True))
    await s.db.commit()
    calc,_=await calculate(s.db,s.eid,{'leave_type':key,'start_date':'2026-10-20','end_date':'2026-10-21','start_time':'22:00','end_time':'07:00'})
    assert calc['days']=='1.000000' and calc['minutes']==480
    assert (await s.recalc('2026-10-20','2026-10-20')).status_code==200
    daily=(await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,10,20)))).scalar_one()
    assert daily.standard_minutes==480
