"""不定时班和免打卡班次。使用合成资料核对原卡、排班和计入日报的时间。"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord
from app.services.attendance_calc import PunchRow, summarize_day
from app.services.attendance_closing_result import calculate as close_day
from app.services.attendance_rules import PunchRule
from app.services.public_attendance_day import evaluate
from app.services.public_attendance_source import ApprovedPublicSource
from app.services.shift_definition import shift_from_row
from tests.test_shift_definition import row, basis, expanded, sample  # noqa: F401

DAY = date(2026, 10, 23)


def cards(*events):
    return [PunchRow(DAY,'punch_'+side,m,employee_id=1,record_id=i)
            for i,(side,m) in enumerate(events,1)]


@pytest.mark.parametrize('events,actual,missing',[
    ([],0,True),([('in',590)],0,True),([('out',955)],0,True),
    ([('in',600),('out',840)],180,False),
    ([('in',540),('out',660),('in',840),('out',1020)],300,False),
    ([('in',540),('out',660),('in',840)],120,True),
    ([('in',540),('in',540),('out',1140)],540,False),
    ([('in',600),('in',660),('out',900)],180,True),
])
def test_actual_pairs_only(events,actual,missing):
    shift=shift_from_row(row(shift_kind='free'))
    record=summarize_day(work_date=DAY,rows=cards(*events),shift=shift,rule=PunchRule())
    assert (record.standard_minutes,record.actual_minutes)==(480,actual)
    assert record.missing_punch is missing and not record.absent
    assert (record.late_minutes,record.early_minutes,record.total_ot_minutes)==(0,0,0)
    assert record.normal_time_basis['mode']=='paired_punches'


@pytest.mark.parametrize('kind,flex',[('fixed',0),('free',0),('flexible',60)])
def test_shift_without_required_punch_uses_planned_times_and_deducts_leave(kind,flex):
    shift=shift_from_row(row(shift_kind=kind,flexible_minutes=flex,punch_required=False))
    record=summarize_day(work_date=DAY,rows=cards(('in',630),('out',1200)),
        shift=shift,rule=PunchRule(),leave_minutes=60,leave_intervals=[(540,600)])
    assert (record.actual_minutes,record.total_ot_minutes,record.missing_punch)==(420,0,False)
    assert record.normal_time_basis==dict(mode='schedule',intervals=[(540,720),(780,1080)],unpaired=False)


def test_approved_leave_only_removes_overlap_with_a_pair():
    shift=shift_from_row(row(shift_kind='free'))
    result=summarize_day(work_date=DAY,rows=cards(('in',600),('out',840)),
        shift=shift,rule=PunchRule(),leave_minutes=60,leave_intervals=[(780,840)])
    assert result.actual_minutes==120 and result.leave_minutes==60


def test_outing_that_needs_punch_keeps_its_requirement_on_a_no_punch_shift():
    shift=shift_from_row(row(punch_required=False))
    source=ApprovedPublicSource(1,2,'source','a'*64,1,'outing',DAY,DAY,540,660)
    result=evaluate(employee_id=1,day=DAY,shift=shift,cards=[],sources=[source],punch_required={'outing':True})
    assert result['normal_selected_card_ids']==[] and not result['normal_missing_punch']
    assert result['public_missing_punch'] and result['coverage']['punch_minutes']==0
    closed=close_day(result['coverage'],missing_punch=True,confirmed=True)
    assert (closed['actual_minutes'],closed['absent_minutes'])==(360,120)


def test_closed_free_day_counts_complete_out_of_schedule_pairs_without_filling_gaps():
    shift=shift_from_row(row(shift_kind='free'))
    day=evaluate(employee_id=1,day=DAY,shift=shift,cards=cards(('in',360),('out',480),('in',660),('out',840),('in',950)),
                 sources=[],punch_required={})
    assert day['normal_missing_punch']
    result=close_day(day['coverage'],missing_punch=True,confirmed=True)
    assert (result['actual_minutes'],result['absent_minutes'])==(240,240)


@pytest.mark.asyncio
async def test_daily_change_in_role_workflow_preserves_real_cards_and_legacy_edit(basis):
    s=basis
    shift=await s.db.get(AttendanceShift,s.shiftid)
    url=f'/api/v1/attendance/shifts/{s.shiftid}'
    payload=dict(code=shift.code,name=shift.name,shift_kind='free',start_minute=540,end_minute=1080,
                 break_start_minute=720,break_end_minute=780)
    response=await s.client.put(url,json=payload)
    assert response.status_code==200 and response.json()['punch_required'] is True,response.text
    events=[('in',540),('out',660),('in',840)]
    for side,m in events:
        s.db.add(PunchRecord(employee_id=s.eid,work_date=DAY,punch_type='punch_'+side,punch_minute=m,
                             source_system='csv',external_id=uuid4().hex,content_hash='a'*64))
    await s.db.commit()
    async def read_daily():
        r=await s.recalc(str(DAY),str(DAY))
        assert r.status_code==200,r.text
        daily=await s.db.scalar(select(DailyAttendance).where(
            DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==DAY).execution_options(populate_existing=True))
        detail=await s.client.get(f'/api/v1/attendance/records/{daily.id}/detail')
        assert detail.status_code==200,detail.text
        assert detail.json()['record']['normal_time_basis']==daily.normal_time_basis
        return daily
    result=await read_daily()
    assert (result.actual_minutes,result.is_missing_punch,result.is_absent)==(120,True,False)
    assert result.normal_time_basis['intervals']==[[540,660]]
    r=await s.client.put(url,json=dict(payload,punch_required=False))
    assert r.status_code==200 and r.json()['punch_required'] is False,r.text
    r=await s.client.put(url,json=payload)
    assert r.status_code==200 and r.json()['punch_required'] is False,r.text
    result=await read_daily()
    assert result.actual_minutes==480 and not result.is_missing_punch
    assert result.normal_time_basis['mode']=='schedule'
    assert await s.db.scalar(select(func.count(PunchRecord.id)).where(
        PunchRecord.employee_id==s.eid,PunchRecord.work_date==DAY))==3
