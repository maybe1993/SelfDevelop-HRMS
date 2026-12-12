"""公出实际出勤：完整隔离数据库、来源、权限和旧资料保护。"""
from copy import deepcopy
from datetime import date
import pytest
import pytest_asyncio
from sqlalchemy import select, delete

from app.models.attendance import (AttendanceSpecial, OutingRule, PunchRecord, DailyAttendance,
                                   ShiftSchedule, AttendanceMonthSummary, AttendanceShift)
from app.models.approval import FlowInstance, PublicOutingApprovalEffect
from app.models.public_attendance import PublicAttendanceVersion, PublicAttendanceEvent
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.attendance_punch_tolerance import AttendancePunchTolerance, AttendancePunchToleranceEmployee
from app.models.day_policy import AttendanceDayVersion
from app.services import public_outing_versions as reviews
from app.services.public_attendance_execution import context
from app.services.attendance_freshness import status
from tests.test_public_outing_preview import preview_sample, public, completion, requests_sample, sample
from tests.test_approval_completion import act
from tests.test_exempt_payroll import wage, execution, full, detail as wage_detail
from tests.test_exempt_execution import enabled as exempt_enabled

BASE='/api/v1/attendance/public-attendance'
D=date(2026,11,2)


def good(response,code=200):
    assert response.status_code==code,response.text
    return response.json()


@pytest_asyncio.fixture
async def public_calc(preview_sample):
    s=preview_sample;s.eid=s.people[0].id
    s.outing=await s.db.get(OutingRule,s.preview_body['source_id'])
    s.outing.punch_required=False
    await s.db.commit()
    async def binding(source,scene,plan_id=None):
        r=good(await s.client.post('/api/v1/attendance/public-outing-rule-versions',json=dict(
            source_id=source.id,expected_digest=reviews.digest(reviews.snapshot(source)),employee_ids=[s.eid],
            effective_from='2026-11-01',effective_to='2026-11-30')),201)
        if plan_id is None:
            from app.services.day_policy_rules import DEFAULTS
            p=good(await s.client.post('/api/v1/attendance/settings/day-policies',json=dict(DEFAULTS,
                name='合成公出排班日',scenario=scene,method='schedule_day',scope_type='employee',scope_values=[s.eid],
                effective_from='2026-11-01',effective_to='2026-11-30')),201)
        else:
            row=await s.db.get(AttendanceDayVersion,plan_id);p=dict(id=row.id,digest=row.digest)
        event=good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/enabled",
            json=dict(expected_digest=p['digest'],expected_event_id=0)))
        return dict(rule_id=r['id'],expected_rule_digest=r['digest'],day_id=p['id'],expected_day_digest=p['digest'],event_id=event['event_id'])
    s.bind=binding
    s.public_body=dict(name='合成公出实际出勤',replaces_id=None,outing=await binding(s.outing,'outing',s.preview_body['version_id']),
        trip=None,employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')
    async def create(**kw):return await s.client.post(BASE,json=s.public_body|kw)
    async def action(row,kind='enabled',**kw):return await s.client.post(f"{BASE}/{row['id']}/actions",json=dict(
        checksum=row['digest'],expected_event_id=row['last_event_id'],action=kind,reason='合成核对操作')|kw)
    async def recalc(**kw):return await s.client.post('/api/v1/attendance/calculate',json=dict(
        employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03',use_schedule=True)|kw)
    s.pcreate=create;s.paction=action;s.precalc=recalc
    yield s


async def enabled(s,**kw):return good(await s.paction(good(await s.pcreate(**kw),201)))


async def rows(s):
    return (await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,
        DailyAttendance.work_date.between(D,date(2026,11,3))).order_by(DailyAttendance.work_date)
        .execution_options(populate_existing=True))).all()


def raw(data):
    omitted={'public_result','public_basis','input_signature','updated_at','calculated_at'}
    return [{c.name:getattr(r,c.name) for c in r.__table__.columns if c.name not in omitted} for r in data]


@pytest.mark.asyncio
async def test_first_hour_only_with_one_card_and_result_used_everywhere(public_calc):
    s=public_calc
    await s.approved(start_time='09:00',end_time='10:00')
    s.db.add(PunchRecord(employee_id=s.eid,work_date=D,punch_type='punch_out',punch_minute=1080,
        source_system='csv',external_id=s.prefix+'end',content_hash='c'*64));await s.db.commit()
    good(await s.precalc());before=deepcopy(raw(await rows(s)))
    x=await enabled(s);assert x['state']=='enabled'
    good(await s.precalc());data=await rows(s);v=data[0].public_result
    assert raw(data)==before and data[0].actual_minutes==0 and v['actual_minutes']==60
    assert v['unproved_minutes']==420 and v['is_missing_punch'] and not v['is_absent']
    assert not (await status(s.db,[s.eid],D,date(2026,11,3)))[1]
    own=good(await s.client.get('/api/v1/my/attendance/summary?period=2026-11'))
    assert own['summary']['worked_days']==1 and own['days'][0]['actual_minutes']==0
    assert own['days'][0]['attendance_result']['actual_minutes']==60
    listing=good(await s.client.get('/api/v1/attendance/records?start_date=2026-11-02&end_date=2026-11-03&exception_only=true'))
    assert listing['total']==2 and listing['items'][-1]['attendance_result']['actual_minutes']==60
    from app.services.payroll_inputs import aggregate_attendance
    wage=aggregate_attendance(data)
    assert wage.actual_minutes==60 and wage.missing_punch_days==2 and wage.absent_days==0
    basis=deepcopy([r.public_basis for r in data]);good(await s.precalc())
    assert basis==[r.public_basis for r in await rows(s)]


@pytest.mark.asyncio
async def test_outing_and_trip_coexist_union_cancel_and_source_refresh(public_calc):
    s=public_calc
    trip=OutingRule(name='合成出差',kind='trip',scope_type='all',status='active',punch_required=False,count_rest_days=False)
    s.db.add(trip);await s.db.commit();s.public_body['trip']=await s.bind(trip,'business_trip')
    await s.approved(start_time='09:00',end_time='11:00')
    iid=await s.approved('business_trip',time_mode='specified',start_date='2026-11-02',end_date='2026-11-02',start_time='10:00',end_time='15:00')
    await enabled(s);good(await s.precalc());r=(await rows(s))[0]
    assert r.public_result['actual_minutes']==300 and r.public_basis['day']['coverage']['outing_trip_overlap_minutes']==60
    a=await context(s.db,[s.eid],D,D);b=await context(s.db,[s.eid],D,date(2026,11,3));assert a[(s.eid,D)]==b[(s.eid,D)]
    rec=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))
    good(await s.client.post(f'/api/v1/attendance/public-outing-records/{rec.id}/cancel',json={'reason':'合成取消'}))
    assert (await status(s.db,[s.eid],D,D))[1];assert (await rows(s))[0].public_result['actual_minutes']==300
    good(await s.precalc());assert (await rows(s))[0].public_result['actual_minutes']==120


@pytest.mark.asyncio
async def test_personal_tolerance_does_not_change_unrelated_days_in_shared_public_basis(public_calc):
    from app.services.attendance_inputs import signatures

    s = public_calc
    following_day = date(2026, 11, 3)
    await enabled(s)
    good(await s.precalc())
    before, _ = await signatures(s.db, [s.eid], D, following_day)
    rule = AttendancePunchTolerance(name='单日迟到宽限', start_date=D, end_date=D,
        late_tolerance=5, early_tolerance=5, status='active', created_by=s.actor,
        employees=[AttendancePunchToleranceEmployee(employee_id=s.eid)])
    s.db.add(rule)
    await s.db.flush()
    try:
        contexts = await context(s.db, [s.eid], D, following_day)
        assert contexts[s.eid, D]['alert_tolerances'] == [5, 5]
        assert 'alert_tolerances' not in contexts[s.eid, following_day]
        after, _ = await signatures(s.db, [s.eid], D, following_day)
        assert after[s.eid, D] != before[s.eid, D]
        assert after[s.eid, following_day] == before[s.eid, following_day]
        assert set((await status(s.db, [s.eid], D, following_day))[1]) == {(s.eid, D)}
    finally:
        await s.db.execute(delete(AttendancePunchToleranceEmployee).where(
            AttendancePunchToleranceEmployee.rule_id == rule.id))
        await s.db.execute(delete(AttendancePunchTolerance).where(AttendancePunchTolerance.id == rule.id))
        await s.db.commit()


@pytest.mark.asyncio
async def test_whole_day_public_removes_missing_and_month_keeps_raw(public_calc):
    s=public_calc;await s.approved(start_time='09:00',end_time='18:00')
    await enabled(s);good(await s.precalc());r=(await rows(s))[0]
    assert r.actual_minutes==0 and r.is_missing_punch and r.public_result['actual_minutes']==480
    assert not r.public_result['is_missing_punch']
    listing=good(await s.client.get('/api/v1/attendance/records?start_date=2026-11-02&end_date=2026-11-02&exception_only=true'))
    assert listing['total']==0
    shift_id=await s.db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D))
    s.db.add_all([ShiftSchedule(employee_id=s.eid,work_date=date(2026,11,n),shift_id=shift_id) for n in range(9,31)])
    await s.db.commit();good(await s.precalc(start_date='2026-11-01',end_date='2026-11-30'))
    good(await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-11'))
    m=await s.db.scalar(select(AttendanceMonthSummary).where(AttendanceMonthSummary.employee_id==s.eid))
    assert float(m.actual_days)==0 and m.public_summary['actual_days']==1
    assert m.public_summary['missing_punch_days']==29 and m.missing_punch_days==30
    from app.services.exempt_attendance_result import month_payload
    assert month_payload(m)==m.public_summary
    from app.services.attendance_freshness import snapshot
    wage_basis=await snapshot(s.db,s.eid,date(2026,11,1),date(2026,11,30))
    assert wage_basis['public_attendance']['actual_minutes']==480


@pytest.mark.asyncio
async def test_required_punch_does_not_invent_attendance(public_calc):
    s=public_calc;s.outing.punch_required=True;await s.db.commit()
    binding=await s.bind(s.outing,'outing',s.public_body['outing']['day_id'])
    # 同一归属已启用，重复启用需使用当前事件；另存参数不改变原归属。
    s.public_body['outing']=binding
    await s.approved(start_time='09:00',end_time='10:00');await enabled(s);good(await s.precalc())
    assert (await rows(s))[0].public_result['actual_minutes']==0
    s.db.add_all([PunchRecord(employee_id=s.eid,work_date=D,punch_type=side,punch_minute=n,source_system='csv',
        external_id=s.prefix+side,content_hash='c'*64) for side,n in [('punch_in',570),('punch_out',1080)]])
    await s.db.commit();good(await s.precalc());r=(await rows(s))[0]
    assert r.public_result['actual_minutes']==450 and r.public_result['late_minutes']==30


@pytest.mark.asyncio
async def test_stop_conflict_explicit_replacement_and_stale_event(public_calc):
    s=public_calc;await s.approved(start_time='09:00',end_time='10:00')
    old=await enabled(s);good(await s.precalc());before=deepcopy([r.public_basis for r in await rows(s)])
    stopped=good(await s.paction(old,'stopped'));assert (await s.precalc()).status_code==404
    assert before==[r.public_basis for r in await rows(s)]
    other=good(await s.pcreate(name='并列草稿'),201);assert (await s.paction(other)).status_code==409
    new=await enabled(s,name='明确接替',replaces_id=old['id'])
    assert (await s.paction(stopped)).status_code==409
    good(await s.precalc());assert all(r.public_basis['execution_version_id']==new['id'] for r in await rows(s))


@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['missing_schedule','bad_source','old_source','missing_record','stopped_day','bad_result'])
async def test_bad_sources_whole_batch_preservation_and_repair(public_calc,bad):
    s=public_calc;iid=await s.approved(start_time='09:00',end_time='10:00');await enabled(s);good(await s.precalc())
    if bad=='missing_schedule':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D))
    elif bad=='bad_source':r=await s.db.scalar(select(AttendanceSpecial));r.end_minute=660
    elif bad=='old_source':await s.db.execute(delete(PublicOutingApprovalEffect))
    elif bad=='missing_record':
        await s.db.execute(delete(PublicOutingApprovalEffect));await s.db.execute(delete(AttendanceSpecial))
    elif bad=='stopped_day':
        b=s.public_body['outing'];good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{b['day_id']}/stopped",
            json=dict(expected_digest=b['expected_day_digest'],expected_event_id=b['event_id'])))
    else:
        r=(await rows(s))[0];r.public_result=dict(r.public_result,actual_minutes=999)
        await s.db.commit();assert (await status(s.db,[s.eid],D,D))[1]
        good(await s.precalc());assert (await rows(s))[0].public_result['actual_minutes']==60;return
    await s.db.commit();before=deepcopy([r.public_basis for r in await rows(s)])
    assert (await status(s.db,[s.eid],D,D))[1];assert (await s.precalc()).status_code==404
    assert before==[r.public_basis for r in await rows(s)]


@pytest.mark.asyncio
async def test_period_lock_blocks_state_change_and_source_update(public_calc):
    s=public_calc;x=await enabled(s)
    lock=AttendanceLock(name='合成锁定',employee_ids=[s.eid],start_date=D,end_date=D,reason='核对',created_by=1)
    s.db.add(lock);await s.db.flush();s.db.add(AttendanceLockEvent(lock_id=lock.id,action='locked',reason='核对',actor_id=1));await s.db.commit()
    source_id=s.outing.id;source_name=s.outing.name
    assert (await s.paction(x,'stopped')).status_code==409
    body=dict(name=source_name,kind='outing',scope_type='employee',scope_values=[s.eid],min_minutes=10,
              step_minutes=15,max_minutes=60,punch_required=False,count_rest_days=True)
    assert (await s.client.put(f'/api/v1/attendance/settings/outing-rules/{source_id}',json=body)).status_code==409


@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[{'outing':None},{'employee_ids':[]},{'employee_ids':[True]},
    {'end_date':'2026-12-31'},{'name':'   '}])
async def test_bad_save_never_creates_version(public_calc,patch):
    s=public_calc;assert (await s.pcreate(**patch)).status_code==422
    assert not (await s.db.scalars(select(PublicAttendanceVersion))).all()


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,permissions',[('company',frozenset({'attendance:read'})),
    ('self',frozenset({'attendance:write','attendance:calculate'})),('company',frozenset({'portal:access'}))])
async def test_management_read_and_write_require_existing_roles(public_calc,scope,permissions):
    s=public_calc;s.set_scope(scope,permissions=permissions)
    expected=404 if scope=='self' else 403
    assert (await s.client.get(BASE)).status_code==expected
    assert (await s.pcreate()).status_code==expected
    assert not (await s.db.scalars(select(PublicAttendanceVersion))).all()


@pytest.mark.asyncio
@pytest.mark.parametrize('punch,keys,expected,deducted',[(False,['personal'],120,0),
    (False,[],60,60),(True,[],420,60),(True,['personal'],480,0)])
async def test_public_and_enabled_exemption_merge_without_changing_leave(public_calc,execution,punch,keys,expected,deducted):
    s=public_calc
    await s.approved(start_time='09:00',end_time='10:00')
    await s.approved('leave',start_time='14:00',end_time='15:00',days='.125')
    body=deepcopy(s.full_save);body['policy'].update(punch_exempt=punch,leave_type_keys=keys)
    review=good(await s.client.post('/api/v1/attendance/exempt-review-versions',json=body),201)
    await exempt_enabled(s,rule_version_id=review['id'],expected_rule_digest=review['digest'])
    from app.models.attendance import LeaveRecord,LeaveUsage
    leaves=(await s.db.scalars(select(LeaveRecord))).all();usages=(await s.db.scalars(select(LeaveUsage))).all()
    before=deepcopy([[{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in data] for data in [leaves,usages]])
    await enabled(s);good(await s.precalc());r=(await rows(s))[0]
    assert r.public_result['actual_minutes']==expected and r.public_result['leave_minutes']==deducted
    assert r.leave_minutes==60 and r.exempt_result is not None
    path = f'/api/v1/attendance/records/{r.id}/detail'
    full_basis = deepcopy(r.public_basis)
    original_exemption = deepcopy(r.exempt_basis)
    coverage = full_basis['day']['coverage']
    assert coverage['intervals']['exempt_leave' if keys else 'deducted_leave']
    s.set_scope('company', permissions=frozenset({'attendance:read'}))
    limited = good(await s.client.get(path))
    assert limited['leaves'] == [] and limited['record']['leave_minutes'] == 60
    assert limited['record']['exempt_basis'] is None
    assert limited['record']['public_basis'] == {
        'execution_name': full_basis['execution_name'], 'execution_version_id': full_basis['execution_version_id'],
        'day': {'coverage': {key: coverage[key] for key in ('public_minutes', 'punch_public_overlap_minutes')}},
    }
    s.set_scope('company', permissions=frozenset({'attendance:read', 'leave:read'}))
    authorized = good(await s.client.get(path))
    assert authorized['leaves'] and authorized['record']['public_basis'] == full_basis
    assert authorized['record']['exempt_basis'] == original_exemption
    assert (await rows(s))[0].public_basis == full_basis
    leaves=(await s.db.scalars(select(LeaveRecord).execution_options(populate_existing=True))).all()
    usages=(await s.db.scalars(select(LeaveUsage).execution_options(populate_existing=True))).all()
    after=[[{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in data] for data in [leaves,usages]]
    assert before==after


@pytest.mark.asyncio
async def test_public_hours_overlapping_approved_leave_return_totals_only(public_calc):
    s = public_calc
    await s.approved(start_time='13:00', end_time='16:00')
    await s.approved('leave', start_time='14:00', end_time='15:00', days='.125')
    await enabled(s)
    good(await s.precalc())
    row = (await rows(s))[0]
    original = deepcopy(row.public_basis)
    assert original['day']['coverage']['intervals']['deducted_leave'] == [[840, 900]]
    s.set_scope('company', permissions=frozenset({'attendance:read'}))
    data = good(await s.client.get(f'/api/v1/attendance/records/{row.id}/detail'))
    assert data['leaves'] == []
    assert data['record']['public_basis']['day'] == {
        'coverage': {'public_minutes': 120, 'punch_public_overlap_minutes': 0}}
    assert data['record']['attendance_result']['actual_minutes'] == 120
    assert (await rows(s))[0].public_basis == original


@pytest.mark.asyncio
async def test_actual_payroll_uses_public_minutes_and_stopped_plan_preserves_draft(public_calc,wage):
    s=public_calc;assert s is wage
    await s.approved(start_time='09:00',end_time='10:00');x=await enabled(s)
    good(await s.wrecalc());r=good(await s.wcalc());d=await wage_detail(s,r['task_id'])
    assert d.gross_pay==600 and d.net_pay==600
    explanation=d.attendance_snapshot['public_attendance']
    assert explanation['actual_minutes']==explanation['public_minutes']==60
    assert explanation['unproved_minutes']==900 and explanation['processing_kind']=='public'
    before=deepcopy({c.name:getattr(d,c.name) for c in d.__table__.columns});tid=d.task_id
    good(await s.paction(x,'stopped'))
    assert (await s.wcalc()).status_code==409
    assert (await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={})).status_code==409
    d=await wage_detail(s,tid)
    assert {c.name:getattr(d,c.name) for c in d.__table__.columns}==before


@pytest.mark.asyncio
async def test_public_actual_wage_lock_and_employee_payslip_scope(public_calc,wage):
    s=public_calc
    for day in ['2026-11-02','2026-11-03']:
        await s.approved(date=day,start_time='09:00',end_time='18:00')
    await enabled(s);good(await s.wrecalc());r=good(await s.wcalc());tid=r['task_id'];d=await wage_detail(s,tid);did=d.id
    assert d.gross_pay==9600 and d.net_pay==9600
    original=deepcopy([{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in s.details])
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}))
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/issue-payslips',json={}))
    from app.main import app
    from app.api.deps import get_current_principal
    from app.services.permissions import Principal
    app.dependency_overrides[get_current_principal]=lambda:Principal(s.actor,'synthetic',s.eid,frozenset({'portal:access'}),scopes=(('self',frozenset()),))
    own=good(await s.client.get(f'/api/v1/payroll/my/payslips/{did}'))
    assert own['attendance_explanation']['processing_kind']=='public'
    assert own['attendance_explanation']['actual_minutes']==960
    foreign=next(r for r in s.details if r.employee_id!=s.eid)
    assert (await s.client.get(f'/api/v1/payroll/my/payslips/{foreign.id}')).status_code==404
    assert (await s.wcalc()).status_code==403
    assert original==[{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in s.details]


@pytest.mark.asyncio
async def test_writer_without_calculate_cannot_enable_or_stop(public_calc):
    s=public_calc;x=good(await s.pcreate(),201)
    s.set_scope('company',permissions=frozenset({'attendance:write'}))
    assert (await s.client.get(BASE)).status_code==200
    assert (await s.paction(x)).status_code==403
    assert not (await s.db.scalars(select(PublicAttendanceEvent))).all()


@pytest.mark.asyncio
async def test_crossnight_public_uses_explicit_day_axis_and_neighbor_guard(public_calc):
    s=public_calc
    trip=OutingRule(name='合成跨夜出差',kind='trip',scope_type='all',status='active',punch_required=False,count_rest_days=False)
    s.db.add(trip)
    night=AttendanceShift(code=s.prefix+'night',name='跨夜排班',start_minute=1320,end_minute=360,end_day_offset=1,status='active')
    s.db.add(night);await s.db.flush()
    schedule=await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D))
    schedule.shift_id=night.id
    s.db.add_all([PunchRecord(employee_id=s.eid,work_date=D,punch_type=side,punch_minute=n,source_system='csv',
        external_id=s.prefix+'night'+side,content_hash='d'*64) for side,n in [('punch_in',1380),('punch_out',1800)]])
    await s.db.commit();s.public_body['trip']=await s.bind(trip,'business_trip')
    await s.approved('business_trip',time_mode='specified',start_date='2026-11-02',end_date='2026-11-03',start_time='22:00',end_time='02:00')
    await enabled(s);good(await s.precalc());r=(await rows(s))[0]
    assert r.public_result['actual_minutes']==480 and r.public_result['late_minutes']==0
    assert r.public_basis['day']['coverage']['public_minutes']==240
    before=deepcopy([r.public_basis for r in await rows(s)])
    await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==date(2026,11,1)))
    await s.db.commit();assert (await s.precalc()).status_code==404
    assert before==[r.public_basis for r in await rows(s)]


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_kind',['outing','trip'])
async def test_existing_single_statistic_keeps_its_rules_with_explicit_combined_attendance(public_calc,legacy_kind):
    s=public_calc;s.outing.count_rest_days=False;s.outing.min_minutes=30;s.outing.step_minutes=30;s.outing.max_minutes=60
    await s.db.commit();s.public_body['outing']=await s.bind(s.outing,'outing',s.public_body['outing']['day_id'])
    b=s.public_body['outing']
    trip=OutingRule(name='合成并存出差',kind='trip',scope_type='all',status='active',punch_required=False,count_rest_days=False,min_minutes=30,step_minutes=30,max_minutes=60)
    s.db.add(trip);await s.db.commit();s.public_body['trip']=await s.bind(trip,'business_trip')
    await s.approved(start_time='09:00',end_time='11:00')
    if legacy_kind=='trip':
        await s.approved('business_trip',time_mode='specified',start_date='2026-11-02',end_date='2026-11-02',start_time='10:00',end_time='15:00')
        await enabled(s)
        b=s.public_body['trip']
    legacy_body=dict(name='旧单列统计',rule_version_id=b['rule_id'],expected_rule_digest=b['expected_rule_digest'],
        day_version_id=b['day_id'],expected_day_digest=b['expected_day_digest'],day_event_id=b['event_id'],
        employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03',replaces_id=None)
    endpoint=f'/api/v1/attendance/{legacy_kind}-execution'
    legacy=good(await s.client.post(endpoint,json=legacy_body),201)
    good(await s.client.post(f"{endpoint}/{legacy['id']}/actions",json=dict(
        checksum=legacy['digest'],expected_event_id=0,action='enabled',reason='合成原统计核对')))
    if legacy_kind=='outing':
        await s.approved('business_trip',time_mode='specified',start_date='2026-11-02',end_date='2026-11-02',start_time='10:00',end_time='15:00')
        await enabled(s)
    good(await s.precalc());r=(await rows(s))[0]
    assert getattr(r,f'{legacy_kind}_minutes')==60 and r.public_result['actual_minutes']==300
    assert getattr(r,f'{legacy_kind}_basis')['rule_version_id']==b['rule_id']
    # 旧单列仍不能同时启用另一种单列；放开的是明确启用的实际出勤用途。
    other_kind='trip' if legacy_kind=='outing' else 'outing'
    tb=s.public_body[other_kind];other=good(await s.client.post(f'/api/v1/attendance/{other_kind}-execution',json=dict(
        legacy_body,name='另一种旧单列',rule_version_id=tb['rule_id'],expected_rule_digest=tb['expected_rule_digest'],
        day_version_id=tb['day_id'],expected_day_digest=tb['expected_day_digest'],day_event_id=tb['event_id'])),201)
    assert (await s.client.post(f"/api/v1/attendance/{other_kind}-execution/{other['id']}/actions",json=dict(
        checksum=other['digest'],expected_event_id=0,action='enabled',reason='不应同时开启旧单列'))).status_code==409


@pytest.mark.asyncio
@pytest.mark.parametrize('end_time,needs_card', [('10:00', True), ('18:00', False)])
async def test_missing_notice_rechecks_approved_outing_before_sending(public_calc, end_time, needs_card):
    from app.models.employee_reminder import EmployeeReminder
    from app.services.missing_punch_reminders import check_batch

    s = public_calc
    await s.approved(start_time='09:00', end_time=end_time)
    await enabled(s)
    await check_batch(s.db, date(2026,11,3), 0)
    messages = (await s.db.scalars(select(EmployeeReminder).where(
        EmployeeReminder.employee_id == s.eid, EmployeeReminder.kind == 'missing_punch',
        EmployeeReminder.source_key == D.isoformat()))).all()
    assert bool(messages) is needs_card
    await s.db.rollback()
