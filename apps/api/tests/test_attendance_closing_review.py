"""统一锁定入口的只读核对；不把预览通过当作结账或工资完成。"""
from copy import deepcopy
from datetime import date
import pytest
from sqlalchemy import select, func, delete
from app.models.attendance import DailyAttendance, PunchRecord, LeaveRecord, AttendanceSpecial
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from tests.test_attendance_locks import locks, basis, expanded, sample
from tests.test_attendance_inputs import own_month_only
from tests.test_public_attendance_execution import public_calc, preview_sample, public, completion, requests_sample
from tests.test_public_attendance_execution import enabled as public_enabled, good
from tests.test_exempt_payroll import wage, execution, full
from tests.test_exempt_execution import enabled as exempt_enabled

BASE='/api/v1/attendance/settings/period-locks/preview'
BODY=dict(start_date='2026-10-01',end_date='2026-10-31')


async def snapshot(s):
    rows=(await s.db.scalars(select(DailyAttendance).order_by(DailyAttendance.id)
        .execution_options(populate_existing=True))).all()
    return deepcopy([{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in rows])


async def prepare(s):
    await own_month_only(s)
    # 通用范围夹具含无批准凭据的旧公出；普通考勤正例不使用这类来源。
    await s.db.execute(delete(AttendanceSpecial).where(AttendanceSpecial.employee_id==s.eid))
    await s.db.commit()
    good(await s.recalc())


@pytest.mark.asyncio
async def test_preview_is_readonly_complete_and_paginated_with_stable_basis(locks):
    s=locks;await prepare(s);before=await snapshot(s)
    count=await s.db.scalar(select(func.count()).select_from(AttendanceLockEvent))
    a=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid],page_size=10)))
    b=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid],page_size=10,page=2)))
    assert a['complete'],a
    assert a['total']==31 and len(a['rows'])==len(b['rows'])==10
    assert a['preview_token']==b['preview_token'] and a['rows'][0]['date']!=b['rows'][0]['date']
    assert a['total_projected_absent_minutes']==31*480
    assert all(r['pending_makeup_minutes']==r['projected_absent_minutes']==480 for r in a['rows'])
    assert before==await snapshot(s)
    assert count==await s.db.scalar(select(func.count()).select_from(AttendanceLockEvent))
    assert '仅核对预览' in a['message']


@pytest.mark.asyncio
async def test_manual_adjustment_is_preserved_and_not_silently_replaced(locks):
    s=locks;await prepare(s)
    row=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,10,21)))
    row.actual_minutes=137;row.late_minutes=9;await s.db.commit()
    before=await snapshot(s)
    r=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    assert not r['complete'] and r['preview_token'] is None and r['total_projected_absent_minutes'] is None
    day=next(d for d in r['rows'] if d['date']=='2026-10-21')
    assert any('人工调整' in v for v in day['issues']) and day['current_result']['actual_minutes']==137
    assert before==await snapshot(s)


@pytest.mark.asyncio
async def test_existing_lock_keeps_protection_and_prevents_duplicate_final_review(locks):
    s=locks;await prepare(s);await s.create_lock();before=await snapshot(s)
    r=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    assert not r['complete'] and r['preview_token'] is None and r['issue_days']==1
    assert '已锁定' in r['first_issue']['message']
    assert before==await snapshot(s)


@pytest.mark.asyncio
async def test_changed_input_requires_recalculation_before_new_review(locks):
    s=locks;await prepare(s)
    first=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    from app.models.attendance import AttendanceShift
    shift=await s.db.get(AttendanceShift,s.shiftid);shift.late_tolerance_minutes=5;await s.db.commit()
    changed=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    assert not changed['complete'] and changed['preview_token'] is None
    good(await s.recalc())
    updated=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    assert updated['complete'] and updated['preview_token']!=first['preview_token']


@pytest.mark.asyncio
async def test_complete_late_cards_are_not_counted_as_missing_absence(locks):
    s=locks;await prepare(s)
    s.db.add_all([PunchRecord(employee_id=s.eid,work_date=date(2026,10,21),punch_type=side,
        punch_minute=minute,source_system='csv',external_id='closing-'+side,content_hash='d'*64)
        for side,minute in [('punch_in',600),('punch_out',1080)]])
    await s.db.commit();good(await s.recalc('2026-10-21','2026-10-21'))
    r=good(await s.client.post(BASE,json=dict(employee_ids=[s.eid],start_date='2026-10-21',end_date='2026-10-21')))
    assert r['complete'] and r['rows'][0]['actual_minutes']==420 and r['total_projected_absent_minutes']==0


@pytest.mark.asyncio
async def test_legacy_leave_without_approved_source_is_not_used_to_close(locks):
    s=locks;await prepare(s)
    s.db.add(LeaveRecord(employee_id=s.eid,leave_type='personal',start_date=date(2026,10,21),
        end_date=date(2026,10,21),start_minute=540,end_minute=600,leave_days=1,status='approved'))
    await s.db.commit();good(await s.recalc())
    r=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    assert not r['complete'] and r['preview_token'] is None
    assert any('没有可核对的批准记录' in issue for d in r['rows'] for issue in d['issues'])


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,permissions',[
    ('company',{'attendance:read'}),('company',{'attendance:write'}),
    ('self',{'attendance:write','attendance:calculate'}),
])
async def test_review_requires_manager_calculation_and_company_scope(locks,scope,permissions):
    s=locks;s.set_scope(scope,permissions=frozenset(permissions))
    r=await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid]))
    assert r.status_code in (403,404) and 'preview_token' not in r.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[
    dict(start_date='2026-10-31',end_date='2026-10-01'),
    dict(start_date='2025-01-01',end_date='2026-10-01'),
    dict(start_date='0001-01-01',end_date='0001-01-02'),
    dict(start_date='9999-12-30',end_date='9999-12-31'),
])
async def test_unsupported_range_refuses_without_daily_changes(locks,patch):
    s=locks;before=await snapshot(s)
    r=await s.client.post(BASE,json=BODY|patch|dict(employee_ids=[s.eid]))
    assert r.status_code==409 and before==await snapshot(s)


@pytest.mark.asyncio
async def test_public_one_hour_with_one_out_card_projects_only_seven_hours(public_calc):
    s=public_calc;await s.approved(start_time='09:00',end_time='10:00')
    s.db.add(PunchRecord(employee_id=s.eid,work_date=date(2026,11,2),punch_type='punch_out',
        punch_minute=1080,source_system='csv',external_id=s.prefix+'closing-out',content_hash='e'*64))
    await s.db.commit();await public_enabled(s);good(await s.precalc());before=await snapshot(s)
    r=good(await s.client.post(BASE,json=dict(employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')))
    assert r['complete'],r
    assert r['rows'][0]['actual_minutes']==60
    assert r['rows'][0]['projected_absent_minutes']==420
    assert r['rows'][1]['projected_absent_minutes']==480
    assert before==await snapshot(s)


@pytest.mark.asyncio
async def test_enabled_full_exemption_produces_no_projected_absence(execution):
    s=execution
    await s.approved('leave',start_time='09:00',end_time='10:00',days='0.125')
    await exempt_enabled(s);good(await s.xrecalc());before=await snapshot(s)
    r=good(await s.client.post(BASE,json=dict(employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')))
    assert r['complete'],r
    assert r['total_projected_absent_minutes']==0
    assert all(d['actual_minutes']==d['scheduled_minutes'] for d in r['rows'])
    assert before==await snapshot(s)


@pytest.mark.asyncio
async def test_credible_approved_leave_removed_once_before_missing_absence(public_calc):
    s=public_calc
    await s.approved('leave',start_time='09:00',end_time='10:00',days='0.125')
    good(await s.precalc());before=await snapshot(s)
    r=good(await s.client.post(BASE,json=dict(employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')))
    assert r['complete'],r
    first=r['rows'][0]
    assert first['actual_minutes']==0 and first['deducted_leave_minutes']==60
    assert first['pending_makeup_minutes']==first['projected_absent_minutes']==420
    assert before==await snapshot(s)


@pytest.mark.asyncio
async def test_night_review_requires_explicit_schedule_and_punch_ownership(locks):
    s=locks;await prepare(s)
    from app.models.attendance import AttendanceShift
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.start_minute=1320;shift.end_minute=360;shift.end_day_offset=1
    shift.break_start_minute=180;shift.break_end_minute=210
    await s.db.commit();good(await s.recalc('2026-10-21','2026-10-21'))
    body=dict(employee_ids=[s.eid],start_date='2026-10-21',end_date='2026-10-21')
    r=good(await s.client.post(BASE,json=body))
    assert not r['complete'] and any('跨夜结账' in issue for d in r['rows'] for issue in d['issues'])
    from app.services.day_policy_rules import DEFAULTS
    for scene,method in [('schedule','schedule_day'),('punch','provided_work_date')]:
        p=good(await s.client.post('/api/v1/attendance/settings/day-policies',json=dict(DEFAULTS,
            name='合成结账归属'+scene,scenario=scene,method=method,scope_type='employee',scope_values=[s.eid],
            effective_from='2026-10-01',effective_to='2026-10-31')),201)
        good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/enabled",
            json=dict(expected_digest=p['digest'],expected_event_id=0)))
    good(await s.recalc('2026-10-21','2026-10-21'))
    r=good(await s.client.post(BASE,json=body))
    assert r['complete'] and r['rows'][0]['scheduled_minutes']==450
    assert r['total_projected_absent_minutes']==450


@pytest.mark.asyncio
async def test_rest_shift_does_not_project_absence(locks):
    s=locks;await prepare(s)
    from app.models.attendance import AttendanceShift
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.shift_kind='rest';shift.start_minute=shift.end_minute=0
    shift.break_start_minute=shift.break_end_minute=None
    await s.db.commit();good(await s.recalc('2026-10-21','2026-10-21'))
    r=good(await s.client.post(BASE,json=dict(employee_ids=[s.eid],start_date='2026-10-21',end_date='2026-10-21')))
    assert r['complete'] and r['rows'][0]['scheduled_minutes']==0
    assert r['total_projected_absent_minutes']==0


@pytest.mark.asyncio
async def test_unverified_old_public_record_keeps_review_incomplete(locks):
    s=locks;await own_month_only(s);good(await s.recalc());before=await snapshot(s)
    r=good(await s.client.post(BASE,json=BODY|dict(employee_ids=[s.eid])))
    assert not r['complete'] and r['preview_token'] is None
    assert any('公出缺少完整的批准依据' in issue for d in r['rows'] for issue in d['issues'])
    assert before==await snapshot(s)
