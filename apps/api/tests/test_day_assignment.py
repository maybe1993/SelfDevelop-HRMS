"""普通日报归属方案：明确日期、相邻冲突、版本依据和旧结果保护。"""
from datetime import date,timedelta
from types import SimpleNamespace as N
from uuid import uuid4
import pytest,pytest_asyncio
from sqlalchemy import select,delete
from app.models.attendance import AttendanceShift,ShiftSchedule,PunchRecord,DailyAttendance,LeaveRecord
from app.models.day_policy import AttendanceDayVersion,AttendanceDayEvent
from app.services import day_assignment,day_policy_rules
from app.services.attendance_calc import PunchRow
from app.services.attendance_freshness import status
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from tests.test_attendance_freshness import basis
from tests.test_day_policies import BASE,enable

D=date(2026,10,20)


@pytest_asyncio.fixture
async def assigned(basis,request):
    s=basis;s.anchor=getattr(request,'param',D)
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.start_minute=1320;shift.end_minute=360;shift.end_day_offset=1
    shift.break_start_minute=180;shift.break_end_minute=210
    await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id==s.eid))
    for delta in (-1,0,1):
        day=s.anchor+timedelta(days=delta)
        exists=(await s.db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==day))).scalar_one_or_none()
        if not exists:s.db.add(ShiftSchedule(employee_id=s.eid,work_date=day,shift_id=s.shiftid))
    for kind,minute in [('punch_in',1320),('punch_out',1800)]:
        s.db.add(PunchRecord(employee_id=s.eid,work_date=s.anchor,punch_type=kind,punch_minute=minute,source_system='ASSIGN-SYNTHETIC',external_id=uuid4().hex,content_hash='a'*64))
    await s.db.commit()
    response=await s.recalc(str(s.anchor),str(s.anchor));assert response.status_code==200,response.text
    return s


async def plan(s,scene,method=None,scope_type='employee',scope_values=None):
    method=method or {'schedule':'schedule_day','punch':'provided_work_date','leave_attendance':'schedule_day'}[scene]
    body=dict(day_policy_rules.DEFAULTS,name='合成'+scene,scenario=scene,method=method,
              scope_type=scope_type,scope_values=scope_values if scope_values is not None else [s.eid],
              effective_from=str(s.anchor),effective_to=str(s.anchor))
    r=await s.client.post(BASE,json=body);assert r.status_code==201,r.text
    saved=r.json();r=await enable(s,saved);assert r.status_code==200,r.text
    return r.json()


async def daily(s):
    return (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==s.anchor).execution_options(populate_existing=True))).scalar_one()


async def unchanged(s):
    rows=(await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.work_date).execution_options(populate_existing=True))).scalars().all()
    return [(r.id,r.input_signature,str(r.calculated_at),r.actual_minutes,r.day_ownership_basis) for r in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize('scenes',[['schedule'],['punch'],['schedule','punch']])
async def test_independent_normal_day_ownership_without_overtime_versions(assigned,scenes):
    s=assigned;old=await daily(s);before=(old.actual_minutes,old.standard_minutes,old.workday_ot_minutes)
    original=(await s.db.execute(select(PunchRecord.id,PunchRecord.work_date,PunchRecord.punch_minute).where(PunchRecord.employee_id==s.eid).order_by(PunchRecord.id))).all()
    assert old.day_ownership_basis is None and old.overtime_basis is None
    versions=[await plan(s,scene) for scene in scenes]
    assert (await daily(s)).day_ownership_basis is None
    assert len((await status(s.db,[s.eid],s.anchor,s.anchor))[1])==1
    r=await s.recalc(str(s.anchor),str(s.anchor));assert r.status_code==200,r.text
    row=await daily(s);assert (row.actual_minutes,row.standard_minutes,row.workday_ot_minutes)==before and row.actual_minutes==450
    assert row.overtime_basis is None
    refs=row.day_ownership_basis['versions'];assert {r['version_id'] for r in refs}=={v['id'] for v in versions}
    assert not (await status(s.db,[s.eid],s.anchor,s.anchor))[1]
    detail=await s.client.get(f'/api/v1/attendance/records/{row.id}/detail');assert detail.status_code==200,detail.text
    assert detail.json()['punches'][-1]['time']=='次日 06:00'
    assert detail.json()['record']['day_ownership_basis']['versions']==refs
    assert original==(await s.db.execute(select(PunchRecord.id,PunchRecord.work_date,PunchRecord.punch_minute).where(PunchRecord.employee_id==s.eid).order_by(PunchRecord.id))).all()


@pytest.mark.asyncio
async def test_stopped_employee_plan_blocks_company_fallback_and_preserves_whole_batch(assigned):
    s=assigned;await plan(s,'punch',scope_type='company',scope_values=[]);v=await plan(s,'punch')
    assert (await s.recalc()).status_code==200
    row=await daily(s);assert row.day_ownership_basis['versions'][0]['version_id']==v['id']
    r=await enable(s,v,'stopped');assert r.status_code==200,r.text;v=r.json()
    before=await unchanged(s);r=await s.recalc();assert r.status_code==404 and '不能自动改用' in r.text,r.text
    assert await unchanged(s)==before
    assert len((await status(s.db,[s.eid],s.anchor,s.anchor))[1])==1
    r=await enable(s,v);assert r.status_code==200,r.text
    assert (await s.recalc()).status_code==200
    assert (await daily(s)).day_ownership_basis['versions'][0]['event_id']==r.json()['event_id']


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['missing_neighbor','disabled_neighbor','overlap_shift','overlap_cards','neighbor_single','clock_wrap','invalid_minute','unknown_type','current_single_inside_neighbor'])
async def test_ambiguous_sources_block_entire_batch_without_partial_write(assigned,damage):
    s=assigned;await plan(s,'punch');await plan(s,'schedule');assert (await s.recalc()).status_code==200
    neighbor=(await s.db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==s.anchor-timedelta(days=1)))).scalar_one()
    if damage=='missing_neighbor':await s.db.delete(neighbor)
    elif damage in ('disabled_neighbor','overlap_shift'):
        shift=AttendanceShift(code=uuid4().hex[:16],name='合成邻班',start_minute=1380,end_minute=1380,end_day_offset=1,status='disabled' if damage=='disabled_neighbor' else 'active')
        s.db.add(shift);await s.db.flush();neighbor.shift_id=shift.id
    elif damage in ('overlap_cards','neighbor_single'):
        for kind,minute in ([('punch_in',1380),('punch_out',2820)] if damage=='overlap_cards' else [('punch_out',2820)]):
            s.db.add(PunchRecord(employee_id=s.eid,work_date=s.anchor-timedelta(days=1),punch_type=kind,punch_minute=minute,source_system='ASSIGN-NEIGHBOR',external_id=uuid4().hex,content_hash='b'*64))
    elif damage=='current_single_inside_neighbor':
        await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.punch_type=='punch_in'))
        for kind,minute in [('punch_in',300),('punch_out',600)]:s.db.add(PunchRecord(employee_id=s.eid,work_date=s.anchor+timedelta(days=1),punch_type=kind,punch_minute=minute,source_system='ASSIGN-NEIGHBOR',external_id=uuid4().hex,content_hash='b'*64))
    else:
        p=(await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.punch_type=='punch_out'))).scalar_one()
        if damage=='unknown_type':p.punch_type='unknown'
        else:p.punch_minute=360 if damage=='clock_wrap' else 3000
    await s.db.commit();before=await unchanged(s)
    r=await s.recalc();assert r.status_code==404,r.text
    assert await unchanged(s)==before
    assert (await s.calc()).status_code==409


@pytest.mark.asyncio
async def test_missing_card_stays_missing_without_borrowing_next_date(assigned):
    s=assigned;await plan(s,'punch')
    await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.punch_type=='punch_out'));await s.db.commit()
    r=await s.recalc(str(s.anchor),str(s.anchor));assert r.status_code==200,r.text
    row=await daily(s);assert row.is_missing_punch and row.actual_minutes==0


@pytest.mark.asyncio
@pytest.mark.parametrize('assigned',[date(2026,10,31),date(2026,12,31)],indirect=True)
async def test_month_year_boundary_keeps_explicit_schedule_date(assigned):
    s=assigned;await plan(s,'schedule');await plan(s,'punch')
    r=await s.recalc(str(s.anchor),str(s.anchor));assert r.status_code==200,r.text
    row=await daily(s);assert row.work_date==s.anchor and row.actual_minutes==450
    assert row.day_ownership_basis['work_date']==str(s.anchor)
    tail=(await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==s.anchor+timedelta(days=1)))).scalars().all()
    assert not tail


@pytest.mark.asyncio
async def test_neighbor_change_stales_month_report_and_salary_reference(assigned):
    from tests.test_attendance_inputs import own_month_only,report
    s=assigned;await own_month_only(s);await plan(s,'punch');assert (await s.recalc()).status_code==200
    r=await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={});assert r.status_code==200,r.text
    initial=await report(s);assert not initial['needs_refresh']
    assert (await s.calc()).status_code==200
    shift=AttendanceShift(code=uuid4().hex[:16],name='合成相邻休息班',shift_kind='rest',start_minute=0,end_minute=0,status='active');s.db.add(shift);await s.db.flush()
    neighbor=(await s.db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==s.anchor+timedelta(days=1)))).scalar_one();neighbor.shift_id=shift.id;await s.db.commit()
    pending=(await status(s.db,[s.eid],s.anchor,s.anchor))[1];assert len(pending)==1
    assert (await report(s))['needs_refresh'] and (await s.calc()).status_code==409
    assert (await s.recalc(str(s.anchor),str(s.anchor+timedelta(days=1)))).status_code==200
    assert (await s.calc()).status_code==200


@pytest.mark.asyncio
async def test_bad_policy_is_controlled_stale_and_blocks_writes(assigned):
    s=assigned;v=await plan(s,'schedule');assert (await s.recalc()).status_code==200
    row=await s.db.get(AttendanceDayVersion,v['id']);row.snapshot=['broken'];await s.db.commit()
    before=await unchanged(s)
    assert len((await status(s.db,[s.eid],s.anchor,s.anchor))[1])==1
    r=await s.recalc();assert r.status_code==404 and '无法核对' in r.text
    assert await unchanged(s)==before


@pytest.mark.asyncio
@pytest.mark.parametrize('scene,method',[('schedule','end_day'),('schedule','start_day'),('punch','by_schedule'),('punch','natural_day'),('leave_attendance','natural_split')])
async def test_unsupported_mapping_is_still_preview_only(assigned,scene,method):
    s=assigned;body=dict(day_policy_rules.DEFAULTS,name='合成未接入方案',scenario=scene,method=method,scope_type='employee',scope_values=[s.eid],effective_from=str(s.anchor),effective_to=str(s.anchor))
    r=await s.client.post(BASE,json=body);assert r.status_code==201 and not r.json()['consumer_supported']
    assert (await enable(s,r.json())).status_code==404
    assert not (await s.db.execute(select(AttendanceDayEvent))).scalars().all()


def test_boolean_minute_is_not_a_valid_explicit_card():
    with pytest.raises(ValueError):day_assignment.punch_frames({-1:[],0:[PunchRow(D,'punch_in',True)],1:[]})


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['missing','wrong_reference'])
async def test_saved_daily_basis_must_match_current_versions_before_salary(assigned,damage):
    import copy
    s=assigned;await plan(s,'punch');assert (await s.recalc()).status_code==200
    assert (await s.calc()).status_code==200
    row=await daily(s);value=copy.deepcopy(row.day_ownership_basis)
    if damage=='wrong_reference':value['versions'][0]['version_id']+=10000
    row.day_ownership_basis=None if damage=='missing' else value;await s.db.commit()
    record_id=row.id
    pending=(await status(s.db,[s.eid],s.anchor,s.anchor))[1]
    assert len(pending)==1 and '归属依据' in next(iter(pending.values()))
    r=await s.calc();assert r.status_code==409 and '重新计算' in r.text
    detail=await s.client.get(f'/api/v1/attendance/records/{record_id}/detail');assert detail.status_code==200 and detail.json()['record']['needs_recalculation']
    assert (await s.recalc()).status_code==200 and (await s.calc()).status_code==200


@pytest.mark.asyncio
async def test_invalid_selected_scope_can_be_stopped_and_replaced_without_editing_old_version(assigned):
    from app.models.system import Employee
    s=assigned;v=await plan(s,'punch',scope_values=[s.eid,s.other])
    assert (await s.recalc()).status_code==200
    other=await s.db.get(Employee,s.other);other.status='left';await s.db.commit()
    before=await unchanged(s);assert (await s.recalc()).status_code==404;assert await unchanged(s)==before
    r=await enable(s,v,'stopped');assert r.status_code==200,r.text
    body=dict(day_policy_rules.DEFAULTS,plan_id=v['plan_id'],name='合成修订人员范围',scenario='punch',method='provided_work_date',scope_type='employee',scope_values=[s.eid],effective_from=str(s.anchor),effective_to=str(s.anchor))
    r=await s.client.post(BASE,json=body);assert r.status_code==201,r.text
    assert (await enable(s,r.json())).status_code==200
    assert (await s.recalc()).status_code==200
    old=await s.db.get(AttendanceDayVersion,v['id']);assert old.snapshot['scope_values']==[s.eid,s.other]


@pytest.mark.asyncio
async def test_inactive_scope_for_other_employee_does_not_block_unrelated_target(assigned):
    from app.models.system import Employee
    s=assigned;await plan(s,'schedule',scope_values=[s.other])
    other=await s.db.get(Employee,s.other);other.status='left';await s.db.commit()
    assert (await s.recalc()).status_code==200
    assert (await daily(s)).day_ownership_basis is None


@pytest.mark.asyncio
@pytest.mark.parametrize('assigned',[date(2026,10,31)],indirect=True)
async def test_leave_plan_tracks_next_month_inputs_and_blocks_stale_consumers(assigned):
    from tests.test_attendance_inputs import own_month_only,report
    s = assigned
    await own_month_only(s)
    next_day = s.anchor + timedelta(days=1)
    first = LeaveRecord(employee_id=s.eid, leave_type='personal', start_date=next_day,
                        end_date=next_day, start_minute=150, end_minute=240, status='approved')
    second = LeaveRecord(employee_id=s.eid, leave_type='personal', start_date=next_day,
                         end_date=next_day, start_minute=225, end_minute=270, status='approved')
    s.db.add_all([first, second])
    await s.db.commit()
    version = await plan(s, 'leave_attendance')
    assert (await s.recalc()).status_code == 200
    row = await daily(s)
    assert row.leave_minutes == 90
    assert row.day_ownership_basis['versions'][0]['version_id'] == version['id']
    original_digest = row.day_ownership_basis['leave_digest']
    result = await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={})
    assert result.status_code == 200, result.text
    assert not (await report(s))['needs_refresh']
    assert (await s.calc()).status_code == 200

    # 次月单据变化即使没有生成待更新事件，也能从日报依据发现。
    second.status = 'rejected'
    await s.db.commit()
    assert (await report(s))['needs_refresh']
    assert (await s.calc()).status_code == 409

    stopped = await enable(s, version, 'stopped')
    assert stopped.status_code == 200, stopped.text
    before = await unchanged(s)
    denied = await s.recalc()
    assert denied.status_code == 404 and '请假考勤工时归属方案已暂停' in denied.text
    assert await unchanged(s) == before
    resumed = await enable(s, stopped.json())
    assert resumed.status_code == 200, resumed.text
    assert (await s.recalc()).status_code == 200
    row = await daily(s)
    assert row.leave_minutes == 60 and row.day_ownership_basis['leave_digest'] != original_digest
    assert row.day_ownership_basis['versions'][0]['event_id'] == resumed.json()['event_id']
    assert (await s.calc()).status_code == 200
    original = dict(row.day_ownership_basis)
    path = f'/api/v1/attendance/records/{row.id}/detail'
    s.set_scope('company', permissions=frozenset({'attendance:read'}))
    limited = await s.client.get(path)
    assert limited.status_code == 200 and limited.json()['leaves'] == []
    data = limited.json()['record']
    assert data['leave_minutes'] == 60
    assert data['day_ownership_basis'] == {k: original[k] for k in ('policy', 'work_date', 'versions', 'basis')}
    s.set_scope('company', permissions=frozenset({'attendance:read', 'leave:read'}))
    full = await s.client.get(path)
    assert full.status_code == 200 and full.json()['record']['day_ownership_basis'] == original
    assert (await daily(s)).day_ownership_basis == original
