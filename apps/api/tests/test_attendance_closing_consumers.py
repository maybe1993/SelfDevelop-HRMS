"""核定结果的日报、本人页面和工资引用；保留原始结果。"""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from app.models.attendance import AttendanceMonthSummary
from app.models.system import Employee
from app.models.attendance_lock import AttendanceLockEvent
from app.services.attendance_closing_execution import source_state, binding_status
from app.services.attendance_freshness import snapshot, detail_status, AttendanceInputError
from app.services.exempt_attendance_result import display
from app.services.payroll_inputs import aggregate_attendance
from tests.test_attendance_closing_execution import final_lock, locks, basis, expanded, sample, day, good, BASE, DATES

START,END=date(2026,10,1),date(2026,10,31)
MONTH=dict(start_date=str(START),end_date=str(END))


@pytest.mark.asyncio
async def test_daily_detail_and_exception_list_use_same_confirmed_minutes(final_lock):
    s=final_lock;raw=source_state(await day(s))
    assert raw['is_missing_punch'] and not raw['is_absent']
    good(await s.close(),201);r=await day(s)
    daily=good(await s.client.get('/api/v1/attendance/daily',params=DATES))['items'][0]
    records=good(await s.client.get('/api/v1/attendance/records',params=DATES|dict(exception_only=True)))['items']
    detail=good(await s.client.get(f'/api/v1/attendance/records/{r.id}/detail'))['record']
    assert daily['attendance_result']==detail['attendance_result']==records[0]['attendance_result']==display(r)
    assert detail['attendance_result']['absent_minutes']==480
    assert not daily['needs_recalculation'] and not detail['needs_recalculation']
    assert source_state(await day(s))==raw


@pytest.mark.asyncio
async def test_employee_sees_only_own_confirmed_result_and_no_lock_access(final_lock):
    s=final_lock;good(await s.close(),201)
    s.set_scope('self',permissions=frozenset({'portal:access'}))
    result=good(await s.client.get('/api/v1/my/attendance/summary',params=dict(period='2026-10')))
    closed=next(r for r in result['days'] if r['work_date']=='2026-10-21')
    assert closed['attendance_result']['absent_minutes']==480 and not closed['needs_recalculation']
    assert all('employee_id' not in r or r['employee_id']==s.eid for r in result['days'])
    assert (await s.client.get(BASE)).status_code in (403,404)


@pytest.mark.asyncio
async def test_missing_punch_blocks_final_wage_then_confirmation_and_retrial_allow_it(final_lock):
    s=final_lock
    draft=SimpleNamespace(employee_id=s.eid,attendance_snapshot=await snapshot(s.db,s.eid,START,END))
    assert '仍缺卡' in await detail_status(s.db,draft,START,END)
    lock=good(await s.close(dates=MONTH),201)
    assert '重新试算' in await detail_status(s.db,draft,START,END)
    draft.attendance_snapshot=await snapshot(s.db,s.eid,START,END)
    assert draft.attendance_snapshot['closing_attendance']['absent_minutes']==31*480
    assert await detail_status(s.db,draft,START,END) is None
    good(await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason='补卡后重新核对')))
    assert await detail_status(s.db,draft,START,END) is not None


@pytest.mark.asyncio
async def test_personnel_date_change_after_preview_requires_new_review(final_lock):
    s=final_lock
    token=good(await s.client.post(BASE+'/preview',json=DATES|dict(employee_ids=[s.eid])))['preview_token']
    person=await s.db.get(Employee,s.eid);old=person.hire_date
    try:
        person.hire_date=datetime(2026,10,22,tzinfo=timezone.utc);await s.db.commit()
        assert (await s.close(token)).status_code==409
        assert (await day(s)).closing_result is None
    finally:
        person.hire_date=old;await s.db.commit()


@pytest.mark.asyncio
async def test_personnel_change_after_confirmation_blocks_use_but_reasoned_unlock_allowed(final_lock):
    s=final_lock;lock=good(await s.close(),201);row=await day(s);raw=source_state(row)
    person=await s.db.get(Employee,s.eid);old=person.leave_date
    try:
        person.leave_date=datetime(2026,10,20,tzinfo=timezone.utc);await s.db.commit()
        assert await binding_status(s.db,[row])
        with pytest.raises(AttendanceInputError):await snapshot(s.db,s.eid,START,END)
        good(await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason='人员日期变动后重新核对')))
        assert source_state(await day(s))==raw and (await day(s)).closing_result is None
    finally:
        person.leave_date=old;await s.db.commit()


@pytest.mark.asyncio
async def test_missing_original_lock_event_proof_cannot_be_used_for_wages(final_lock):
    s=final_lock;lock=good(await s.close(),201)
    event=await s.db.get(AttendanceLockEvent,lock['event_id']);old=deepcopy(event.closing_basis)
    event.closing_basis=None;await s.db.commit()
    assert await binding_status(s.db,[await day(s)])
    with pytest.raises(AttendanceInputError):await snapshot(s.db,s.eid,START,END)
    event.closing_basis=old;await s.db.commit()


def test_aggregation_refuses_confirmed_minutes_without_verifiable_proof():
    value=dict(standard_minutes=480,actual_minutes=60,late_minutes=0,early_leave_minutes=0,
               is_absent=True,is_missing_punch=True,leave_minutes=0,absent_minutes=420)
    row=SimpleNamespace(closing_result=value,public_result=None,exempt_result=None,
        workday_ot_minutes=0,restday_ot_minutes=0,holiday_ot_minutes=0)
    # 独立聚合先验证有效性；缺少依据绝不能用于算薪。
    from app.services.payroll_insurance import PayrollBasisError
    with pytest.raises(PayrollBasisError):aggregate_attendance([row])


@pytest.mark.asyncio
@pytest.mark.parametrize('stored',[True,False])
async def test_locked_month_reads_current_daily_result_without_overwriting_stored_report(final_lock,stored):
    s=final_lock
    existing=await s.db.scalar(select(AttendanceMonthSummary).where(
        AttendanceMonthSummary.employee_id==s.eid,AttendanceMonthSummary.period=='2026-10'))
    if existing is not None:
        await s.db.delete(existing);await s.db.commit()
    saved=None
    if stored:
        saved=AttendanceMonthSummary(employee_id=s.eid,period='2026-10',should_come_days=31,
            actual_days=Decimal('7.5'),absent_days=Decimal('3'),missing_punch_days=5,
            leave_days_by_type='{"manual": 2}')
        s.db.add(saved);await s.db.commit();await s.db.refresh(saved)
        before={c.name:deepcopy(getattr(saved,c.name)) for c in saved.__table__.columns}
    good(await s.close(dates=MONTH),201)
    item=good(await s.client.get('/api/v1/attendance/monthly-report',params=dict(period='2026-10')))['items'][0]
    assert item['uses_daily_closing'] and item['stored_summary_available'] is stored
    assert not item['needs_refresh'] and item['attendance_result']['actual_minutes']==0
    assert item['attendance_result']['confirmed_absent_minutes']==31*480
    assert item['attendance_result']['leave_days_by_type']=={}
    assert (await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={})).status_code==409
    if saved:
        await s.db.refresh(saved)
        assert {c.name:getattr(saved,c.name) for c in saved.__table__.columns}==before
    else:
        assert await s.db.scalar(select(AttendanceMonthSummary.id).where(
            AttendanceMonthSummary.employee_id==s.eid,AttendanceMonthSummary.period=='2026-10')) is None


@pytest.mark.asyncio
async def test_month_rejects_unverifiable_closing_basis_and_respects_staff_scope(final_lock):
    s=final_lock;good(await s.close(dates=MONTH),201)
    person=await s.db.get(Employee,s.eid);old=person.leave_date
    try:
        person.leave_date=datetime(2026,10,20,tzinfo=timezone.utc);await s.db.commit()
        item=good(await s.client.get('/api/v1/attendance/monthly-report',params=dict(period='2026-10')))['items'][0]
        assert item['needs_refresh'] and item['attendance_result'] is None and not item['uses_daily_closing']
        s.set_scope('self',own=False,permissions=frozenset({'attendance:read'}))
        assert good(await s.client.get('/api/v1/attendance/monthly-report',params=dict(period='2026-10')))['items']==[]
    finally:
        person.leave_date=old;await s.db.commit()


@pytest.mark.asyncio
async def test_partial_month_only_counts_confirmed_day_as_absence(final_lock):
    s=final_lock;good(await s.close(),201)
    item=good(await s.client.get('/api/v1/attendance/monthly-report',params=dict(period='2026-10')))['items'][0]
    value=item['attendance_result']
    assert value['absent_days']==1 and value['confirmed_absent_minutes']==480
    assert value['missing_punch_days']==31
