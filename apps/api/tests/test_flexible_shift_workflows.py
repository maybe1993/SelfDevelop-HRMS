"""弹性班在提前请假、公出、补卡和考勤锁定中的衔接，只使用服务器合成资料。"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import AttendanceShift, DailyAttendance, LeaveUsage, PunchRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.services.exempt_full_preview import candidate
from app.services.punch_selection import shift_for_cards
from app.services.shift_definition import shift_from_row
from tests.test_approval_completion import act
from tests.test_hs02_sessions import accounts
from tests.test_makeup_transactions import DAY, makeup_transaction, approve, concurrent_requests
from tests.test_leave_usage import quota
from tests.test_public_attendance_day import card, source, run, result
from tests.test_public_attendance_execution import public_calc, preview_sample, public, completion, requests_sample, sample, enabled, rows, good
from tests.test_shift_definition import row


async def change_to_flex(db, eid):
    raw = await db.scalar(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id == eid, ShiftSchedule.work_date == DAY))
    raw.shift_kind, raw.flexible_minutes = 'flexible', 60
    raw.start_minute, raw.end_minute, raw.end_day_offset = 540, 1080, 0
    raw.break_start_minute, raw.break_end_minute = 720, 780
    await db.commit()


@pytest.mark.asyncio
async def test_advance_leave_quota_stays_planned_while_public_and_daily_follow_actual_shift(public_calc):
    s = public_calc
    await change_to_flex(s.db, s.eid)
    q = await quota(s)
    # 无上班卡时先请17:00到18:30；计划18:00下班，仅预留1小时。
    request, _ = await s.create(detail={'start_time':'17:00','end_time':'18:30','days':'0.125'})
    iid = good(request,201)['instance_id']
    await s.db.refresh(q)
    assert q.reserved_days == Decimal('0.125')
    for side, clock in [('punch_in',630),('punch_out',1140)]:
        s.db.add(PunchRecord(employee_id=s.eid,work_date=DAY,punch_type=side,punch_minute=clock,
            source_system='csv',external_id=uuid4().hex,content_hash='8'*64))
    await s.db.commit()
    good(await act(s,iid))
    await s.approved(start_time='18:30',end_time='19:30')
    preview=good(await s.preview())['items'][0]['days'][0]
    assert preview['candidate_minutes']==60 and preview['work_intervals']==[[630,720],[780,1170]],preview
    await enabled(s)
    good(await s.precalc())
    day=(await rows(s))[0]
    assert (day.leave_minutes,day.late_minutes,day.early_leave_minutes)==(90,30,30)
    v=day.public_result
    assert (v['actual_minutes'],v['late_minutes'],v['early_leave_minutes'],v['leave_minutes'])==(390,30,0,90),v
    await s.db.refresh(q)
    charged=await s.db.scalar(select(LeaveUsage).where(LeaveUsage.instance_id==iid))
    assert (q.used_days,q.reserved_days,charged.calculation['minutes'])==(Decimal('0.125'),0,60)


@pytest.mark.asyncio
async def test_employee_makes_up_actual_flexible_pair_approved_then_closed_at_same_times(makeup_transaction):
    s=makeup_transaction
    async with s.factory() as db:
        await change_to_flex(db,s.eid)
    lock_id = None
    try:
        _, node = await s.submit_makeup(dict(work_date=str(DAY),date=str(DAY),time='10:30',punch_type='punch_in',
            out_date=str(DAY),out_time='19:30',note='登记当天实际到岗和离岗时刻'))
        good(await approve(s.makeup_admin,node))
        body=dict(employee_ids=[s.eid],start_date=str(DAY),end_date=str(DAY))
        good(await s.makeup_admin.post('/api/v1/attendance/calculate',json=body))
        path='/api/v1/attendance/settings/period-locks'
        preview=good(await s.makeup_admin.post(path+'/preview',json=body))
        locked=good(await s.makeup_admin.post(path,json=dict(**body,preview_token=preview['preview_token'],
            name='合成弹性班考勤锁定',reason='两次打卡已核对')),201)
        lock_id=locked['id']
        async with s.factory() as db:
            saved=await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,
                DailyAttendance.work_date==DAY))
            assert (saved.actual_minutes,saved.late_minutes,saved.early_leave_minutes)==(480,30,0)
            assert (saved.closing_result['actual_minutes'],saved.closing_result['late_minutes'],
                    saved.closing_result['absent_minutes'])==(480,30,0)
        skipped=good(await s.makeup_admin.post('/api/v1/attendance/calculate',json=body))
        assert skipped['computed_days']==0
    finally:
        async with s.factory() as db:
            if lock_id:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock_id))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock_id))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid))
            await db.commit()


@pytest.mark.parametrize('kind',['outing','business_trip'])
def test_flex_lateness_only_excuses_the_approved_part_without_creating_work_time(kind):
    cards=[card('punch_in',630),card('punch_out',1170,2)]
    shift=shift_for_cards(DAY,shift_from_row(row(shift_kind='flexible',flexible_minutes=60)),cards,[])
    approved=source(600,615,kind=kind)
    value,_=result(run(cards,[approved],shift=shift))
    assert (value['actual_minutes'],value['late_minutes'],value['early_leave_minutes'])==(480,15,0)
    value,_=result(run(cards,[approved],shift=shift,punch_required={kind:True}))
    assert value['late_minutes']==30


def test_exemption_uses_shifted_work_and_preserves_lateness_unless_punch_is_exempt():
    cards=[card('punch_in',630),card('punch_out',1140,2)]
    shift=shift_for_cards(DAY,shift_from_row(row(shift_kind='flexible',flexible_minutes=60)),cards,[])
    leave=SimpleNamespace(start_date=DAY,end_date=DAY,start_minute=1080,end_minute=1140,leave_type='personal')
    for exempt, expected, late in [(False,390,30),(True,420,None)]:
        v=candidate(DAY,shift,cards,[leave],dict(punch_exempt=exempt,leave_type_keys=[]))
        assert (v['candidate_minutes'],v['deducted_leave_minutes'],v.get('flex_late_minutes'))==(expected,60,late)


def test_late_extra_device_card_cannot_move_the_accepted_arrival_or_excuse_lateness():
    from app.services.actual_attendance_shifts import late_span
    cards=[card('punch_in',600,1,source_system='makeup_approval'),
           card('punch_in',660,2,source_system='device',authenticated_device=True),card('punch_out',1140,3)]
    shift=shift_for_cards(DAY,shift_from_row(row(shift_kind='flexible',flexible_minutes=60)),cards,[])
    assert shift.selected_arrival==600 and late_span(shift)==[]
    # 班头公出到10:30时，10:00和11:00两张卡等距，仍由人事核对。
    with pytest.raises(ValueError,match='一样近'):
        run(cards,[source(600,630)],shift=shift)
    day=run(cards,[source(640,650)],shift=shift)
    assert day['flex_late_minutes']==0
    value,_=result(day)
    assert value['late_minutes']==0 and value['actual_minutes']==480


@pytest.mark.asyncio
async def test_next_day_leave_checks_the_flexible_tail_only_with_clear_ownership(public_calc):
    from datetime import timedelta
    from app.services.actual_attendance_shifts import leave_hits_previous_shift
    from app.services.day_policy_rules import DEFAULTS
    s=public_calc
    await change_to_flex(s.db,s.eid)
    raw=await s.db.scalar(select(AttendanceShift).join(ShiftSchedule).where(
        ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==DAY))
    s.db.add(PunchRecord(employee_id=s.eid,work_date=DAY,punch_type='punch_in',punch_minute=1000,
        source_system='csv',external_id=uuid4().hex,content_hash='2'*64))
    await s.db.commit()
    tomorrow=DAY+timedelta(days=1)
    leave=SimpleNamespace(employee_id=s.eid,start_date=tomorrow,end_date=tomorrow,start_minute=5,end_minute=35)
    with pytest.raises(ValueError,match='归属'):
        await leave_hits_previous_shift(s.db,leave,DAY,raw)
    path='/api/v1/attendance/settings/day-policies'
    for scene,method in [('schedule','schedule_day'),('punch','provided_work_date')]:
        saved=good(await s.client.post(path,json=dict(DEFAULTS,name='合成弹性归属'+scene,scenario=scene,
            method=method,scope_type='employee',scope_values=[s.eid],effective_from=str(DAY),effective_to=str(DAY))),201)
        good(await s.client.post(f"{path}/{saved['id']}/enabled",json=dict(expected_digest=saved['digest'],
            expected_event_id=saved['event_id'])))
    assert await leave_hits_previous_shift(s.db,leave,DAY,raw)
    leave.start_minute,leave.end_minute=45,60
    assert not await leave_hits_previous_shift(s.db,leave,DAY,raw)
