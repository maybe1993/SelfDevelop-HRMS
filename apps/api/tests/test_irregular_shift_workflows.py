"""核对不定时、免打卡与期间锁定、跨夜归属、加班设置同时使用。"""
from copy import deepcopy
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord
from app.services.attendance_closing_execution import invalid,source_state
from app.services.day_policy_rules import DEFAULTS
from app.services.exempt_full_preview import candidate
from app.services.shift_definition import shift_from_row
from tests.test_attendance_closing_execution import final_lock, locks, basis, expanded, sample, day, good
from tests.test_day_policies import approved,prepare,D
from tests.test_irregular_shift_attendance import row,cards,DAY

LOCK_DAY=date(2026,10,21)


async def add_card(s,day,side,minute):
    s.db.add(PunchRecord(employee_id=s.eid,work_date=day,punch_type='punch_'+side,
                         punch_minute=minute,external_id=uuid4().hex,source_system='csv',content_hash='b'*64))


@pytest.mark.asyncio
@pytest.mark.parametrize('required,actual,absent',[(True,120,360),(False,480,0)])
async def test_lock_free_hours_from_complete_pairs_and_exclude_locked_worker(final_lock,required,actual,absent):
    s=final_lock
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.shift_kind='free'
    shift.punch_required=required
    for side,minute in [('in',540),('out',660),('in',840)]:
        await add_card(s,LOCK_DAY,side,minute)
    await s.db.commit()
    good(await s.recalc(str(LOCK_DAY),str(LOCK_DAY)))
    good(await s.close(),201)
    locked=await day(s)
    assert not invalid(locked)
    assert locked.closing_result['actual_minutes']==actual
    assert locked.closing_result['absent_minutes']==absent
    before=deepcopy(source_state(locked))
    response=good(await s.recalc(str(LOCK_DAY),str(LOCK_DAY)))
    assert [v['employee_id'] for v in response['skipped_locked_employees']]==[s.eid]
    assert source_state(await day(s))==before


@pytest.mark.asyncio
async def test_historical_lock_without_new_basis_remains_verifiable(final_lock):
    s=final_lock
    good(await s.close(),201)
    record=await day(s)
    assert record.normal_time_basis is None
    assert 'normal_time_basis' not in record.closing_basis['source']
    assert not invalid(record)
    # 后加的非空字段必须继续受到旧锁保护。
    record.normal_time_basis={'mode':'schedule','intervals':[[540,1080]],'unpaired':False}
    assert invalid(record)
    record.normal_time_basis=None
    assert not invalid(record)


@pytest.mark.asyncio
@pytest.mark.parametrize('events,expected,intervals',[
    ([('in',1320),('out',1470),('in',1500),('out',1740)],330,[[1320,1470],[1500,1740]]),
    ([('in',1310),('out',1800)],430,[[1310,1800]]),
])
async def test_irregular_cross_midnight_requires_selected_ownership_then_uses_real_dates(basis,events,expected,intervals):
    s=basis
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.shift_kind='free'
    shift.start_minute,shift.end_minute=1320,1860
    shift.break_start_minute,shift.break_end_minute=1560,1620
    for side,m in events:
        await add_card(s,DAY,side,m)
    await s.db.commit()
    r=await s.recalc(str(DAY),str(DAY))
    assert r.status_code==404 and '归属' in r.text,r.text
    path='/api/v1/attendance/settings/day-policies'
    for scene,method in [('schedule','schedule_day'),('punch','provided_work_date')]:
        saved=good(await s.client.post(path,json=dict(DEFAULTS,name='合成不定时归属'+scene,scenario=scene,
            method=method,scope_type='employee',scope_values=[s.eid],effective_from=str(DAY),effective_to=str(DAY))),201)
        good(await s.client.post(f"{path}/{saved['id']}/enabled",json=dict(
            expected_digest=saved['digest'],expected_event_id=saved['event_id'])))
    good(await s.recalc(str(DAY),str(DAY)))
    daily=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==DAY))
    assert daily.actual_minutes==expected and daily.normal_time_basis['intervals']==intervals
    assert not daily.late_minutes and not daily.early_leave_minutes and not daily.workday_ot_minutes


@pytest.mark.asyncio
async def test_irregular_approved_overtime_excludes_gap_in_actual_punches(approved):
    s=approved
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.shift_kind='free'
    shift.start_minute,shift.end_minute=540,1080
    shift.break_start_minute,shift.break_end_minute=720,780
    existing=(await s.db.scalars(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==D))).all()
    for card in existing:card.punch_minute=540 if card.punch_type=='punch_in' else 1110
    await add_card(s,D,'in',1170);await add_card(s,D,'out',1230)
    await s.db.commit()
    await prepare(s)
    await s.create('18:00','20:30','2.5')
    good(await s.recalc(str(D),str(D)))
    record=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==D).execution_options(populate_existing=True))
    assert (record.actual_minutes,record.workday_ot_minutes,record.normal_time_basis)==(570,90,dict(mode='paired_punches',intervals=[[540,1110],[1170,1230]],unpaired=False))
    assert record.overtime_basis['accepted_intervals']==[[1080,1110],[1170,1230]]


def test_time_outside_the_planned_shift_with_only_leave_exempt_keeps_real_hours():
    shift=shift_from_row(row(shift_kind='free'))
    value=candidate(DAY,shift,cards(('in',360),('out',480),('in',600),('out',840)),[],
                    {'punch_exempt':False,'leave_type_keys':[]})
    assert value['candidate_minutes']==300 and not value['missing_punch']
    assert value['skip_punctuality']


def test_device_and_approved_cards_in_different_complete_pairs_both_count():
    from dataclasses import replace
    from app.services.punch_selection import regular_selection
    from app.services.overtime_intervals import calculate
    shift=shift_from_row(row(shift_kind='free'))
    original=cards(('in',540),('out',660),('in',840),('out',1020))
    original=[replace(card, authenticated_device=i!=2,source_system='device' if i!=2 else 'makeup_approval')
              for i,card in enumerate(original)]
    selected,_,evidence=regular_selection(original,DAY,shift,[],0)
    assert [r.record_id for r in selected]==[1,2,3,4] and evidence==[]
    total,spans,_=calculate([(540,1020)],original,shift,'rest')
    assert (total,spans)==(300,[[540,660],[840,1020]])
