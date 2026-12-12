"""统一锁定的核定保存与有原因解锁；仅服务器合成资料。"""
from copy import deepcopy
from decimal import Decimal
from datetime import date
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from app.models.attendance import DailyAttendance
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.services.attendance_closing_execution import invalid, source_state
from tests.test_attendance_closing_review import (
    locks, basis, expanded, sample, prepare, snapshot, public_calc, preview_sample,
    public, completion, requests_sample, public_enabled, good,
)

BASE = '/api/v1/attendance/settings/period-locks'
DATES = dict(start_date='2026-10-21', end_date='2026-10-21')


@pytest_asyncio.fixture
async def final_lock(locks):
    s = locks
    await prepare(s)
    created = []
    async def close(token=None, dates=None):
        body = (dates or DATES) | dict(employee_ids=[s.eid])
        if token is None:
            token = good(await s.client.post(BASE+'/preview', json=body))['preview_token']
        r = await s.client.post(BASE, json=body | dict(name='合成缺卡核定', reason='核对后确认', preview_token=token))
        if r.status_code == 201:
            created.append(r.json()['id'])
        return r
    s.close = close
    try:
        yield s
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(created)))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(created)))
        await s.db.commit()


async def day(s):
    return await s.db.scalar(select(DailyAttendance).where(
        DailyAttendance.employee_id == s.eid, DailyAttendance.work_date == date(2026,10,21))
        .execution_options(populate_existing=True))


@pytest.mark.asyncio
async def test_confirmation_writes_only_new_fields_and_uses_existing_lock_history(final_lock):
    s=final_lock; row=await day(s); before=source_state(row)
    lock=good(await s.close(),201); row=await day(s)
    assert source_state(row)==before and not invalid(row)
    assert row.closing_result['absent_minutes']==480 and row.closing_result['actual_minutes']==0
    assert row.closing_result['is_missing_punch'] and row.closing_result['is_absent']
    assert row.closing_basis['lock_id']==lock['id'] and row.closing_basis['event_id']==lock['event_id']
    event=await s.db.get(AttendanceLockEvent,lock['event_id'])
    assert event.action=='locked' and event.closing_basis['rows'][0]['daily_id']==row.id
    saved=deepcopy(event.closing_basis)
    assert good(await s.recalc())['computed_days']==0
    await s.db.refresh(event)
    assert event.closing_basis==saved and source_state(await day(s))==before


@pytest.mark.asyncio
async def test_reasoned_unlock_clears_only_bound_new_results_and_retains_proof(final_lock):
    s=final_lock; before=source_state(await day(s)); lock=good(await s.close(),201)
    event=await s.db.get(AttendanceLockEvent,lock['event_id']); saved=deepcopy(event.closing_basis)
    r=await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason=' '))
    assert r.status_code==404 and (await day(s)).closing_result is not None
    good(await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason='补卡后重新核对')))
    row=await day(s)
    assert row.closing_result is None and row.closing_basis is None and source_state(row)==before
    await s.db.refresh(event)
    assert event.closing_basis==saved and event.action=='locked'
    assert good(await s.recalc())['computed_days']==31


@pytest.mark.asyncio
async def test_stale_token_refuses_entire_save_without_any_changes(final_lock):
    s=final_lock
    token=good(await s.client.post(BASE+'/preview',json=DATES|dict(employee_ids=[s.eid])))['preview_token']
    row=await day(s);row.actual_minutes=137;await s.db.commit();before=await snapshot(s)
    r=await s.close(token)
    assert r.status_code==409 and before==await snapshot(s)
    assert not (await s.db.scalars(select(AttendanceLock).where(AttendanceLock.name=='合成缺卡核定'))).all()


@pytest.mark.asyncio
async def test_final_confirm_requires_calculate_even_with_company_write(final_lock):
    s=final_lock
    token=good(await s.client.post(BASE+'/preview',json=DATES|dict(employee_ids=[s.eid])))['preview_token']
    s.set_scope('company',permissions=frozenset({'attendance:write'}))
    assert (await s.close(token)).status_code==403
    # 普通保护锁不核定旷工，仍按原维护权限开放。
    await s.create_lock()
    assert (await day(s)).closing_result is None


@pytest.mark.asyncio
async def test_corrupt_final_basis_refuses_unlock_without_partial_clearing(final_lock):
    s=final_lock;lock=good(await s.close(),201);row=await day(s)
    row.closing_result=dict(row.closing_result,absent_minutes=1);await s.db.commit();before=await snapshot(s)
    assert invalid(await day(s))
    r=await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason='核对'))
    assert r.status_code==409 and before==await snapshot(s)


@pytest.mark.asyncio
async def test_confirmation_failure_rolls_back_lock_and_all_daily_writes(final_lock,monkeypatch):
    s=final_lock; before=await snapshot(s)
    from app.services import attendance_closing_execution as execution
    real=execution.confirm
    async def failed(*args):
        await real(*args)
        await args[0].flush()
        raise ValueError('合成写入失败')
    monkeypatch.setattr(execution,'confirm',failed)
    assert (await s.close()).status_code==409
    assert before==await snapshot(s)
    assert not (await s.db.scalars(select(AttendanceLock).where(AttendanceLock.name=='合成缺卡核定'))).all()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['outing', 'leave'])
async def test_confirmed_public_or_leave_hour_is_not_counted_again_as_absence(public_calc,kind):
    s=public_calc
    if kind=='outing':
        await s.approved(start_time='09:00',end_time='10:00')
        from app.models.attendance import PunchRecord
        s.db.add(PunchRecord(employee_id=s.eid,work_date=date(2026,11,2),punch_type='punch_out',
            punch_minute=1080,source_system='csv',external_id=s.prefix+'final-out',content_hash='f'*64))
        await s.db.commit();await public_enabled(s)
    else:
        await s.approved('leave',start_time='09:00',end_time='10:00',days='0.125')
    good(await s.precalc())
    body=dict(employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')
    token=good(await s.client.post(BASE+'/preview',json=body))['preview_token']
    rows=(await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid)
          .execution_options(populate_existing=True))).all()
    before={r.id:source_state(r) for r in rows}
    lock=good(await s.client.post(BASE,json=body|dict(name='合成来源核定',reason='仅核定未证明部分',preview_token=token)),201)
    try:
        row=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,
            DailyAttendance.work_date==date(2026,11,2)).execution_options(populate_existing=True))
        assert not invalid(row) and source_state(row)==before[row.id]
        assert row.closing_result['absent_minutes']==420
        assert row.closing_result['actual_minutes']==(60 if kind=='outing' else 0)
        assert row.closing_result['leave_minutes']==(60 if kind=='leave' else 0)
        assert row.closing_result['is_missing_punch']
        from app.services.payroll_inputs import aggregate_attendance
        totals=aggregate_attendance([row])
        assert totals.absent_days==Decimal('0.875')
        assert totals.actual_minutes==(60 if kind=='outing' else 0)
        path = f'/api/v1/attendance/records/{row.id}/detail'
        saved = deepcopy(row.closing_basis)
        s.set_scope('company', permissions=frozenset({'attendance:read'}))
        limited = good(await s.client.get(path))
        assert limited['leaves'] == [] and limited['record']['closing_basis'] is None
        assert limited['record']['attendance_result']['absent_minutes'] == 420
        s.set_scope('company', permissions=frozenset({'attendance:read', 'leave:read'}))
        authorized = good(await s.client.get(path))
        assert authorized['record']['closing_basis'] == saved
        await s.db.refresh(row)
        assert row.closing_basis == saved and not invalid(row)
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock['id']))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock['id']))
        await s.db.commit()
