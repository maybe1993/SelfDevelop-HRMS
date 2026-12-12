"""出差单列分钟的可信来源、事务回滚、互斥与原出勤保护。"""
from datetime import date
from copy import deepcopy
from dataclasses import replace
import pytest,pytest_asyncio
from sqlalchemy import select,delete,func
from app.main import app
from app.api.deps import get_current_principal
from tests.outing_rule_write_client import accounts, hr_rule_client  # noqa: F401
from app.models.attendance import DailyAttendance,AttendanceSpecial,ShiftSchedule,OutingRule
from app.models.trip_execution import TripExecutionVersion,TripExecutionEvent
from app.models.outing_execution import OutingExecutionVersion,OutingExecutionEvent
from app.services import public_outing_versions as reviews,trip_execution as service
from app.services.attendance_freshness import status
from app.services.day_policy_rules import DEFAULTS
from tests.test_business_trip_preview import trip_sample,preview_sample,public,completion,requests_sample,sample
BASE='/api/v1/attendance/trip-execution'

@pytest_asyncio.fixture
async def trip_execution(trip_sample):
 s=trip_sample;s.eid=s.people[0].id;src=s.trip_source;src.punch_required=False;src.count_rest_days=False;src.min_minutes=60;src.step_minutes=30;src.max_minutes=360;await s.db.commit()
 v,_=await reviews.save(s.db,src.id,reviews.digest(reviews.snapshot(src)),[s.eid],date(2026,11,1),date(2026,12,2),s.actor);await s.db.commit()
 p=s.trip_plan;r=await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/enabled",json=dict(expected_digest=p['digest'],expected_event_id=0));assert r.status_code==200,r.text;p=r.json()
 s.treview=v;s.tplan=p;s.xbody=dict(name='合成出差单列',replaces_id=None,rule_version_id=v.id,expected_rule_digest=v.digest,day_version_id=p['id'],expected_day_digest=p['digest'],day_event_id=p['event_id'],employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')
 async def create(**kw):return await s.client.post(BASE,json=s.xbody|kw)
 async def action(row,kind='enabled',**kw):return await s.client.post(f"{BASE}/{row['id']}/actions",json=dict(checksum=row['digest'],expected_event_id=row['last_event_id'],action=kind,reason='核对后操作')|kw)
 async def recalc(ids=None,start='2026-11-02',end='2026-11-03'):return await s.client.post('/api/v1/attendance/calculate',json=dict(employee_ids=ids or [s.eid],start_date=start,end_date=end,use_schedule=True))
 s.xcreate=create;s.xaction=action;s.xrecalc=recalc;yield s

def good(r,code=200):assert r.status_code==code,r.text;return r.json()
async def created(s,**kw):return good(await s.xcreate(**kw),201)
async def enabled(s,row,kind='enabled',**kw):return good(await s.xaction(row,kind,**kw))
async def daily(s):return (await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.work_date).execution_options(populate_existing=True))).all()
def originals(rows):return [{c.name:getattr(r,c.name) for c in DailyAttendance.__table__.columns if c.name not in ('trip_minutes','trip_basis','input_signature','calculated_at','updated_at')} for r in rows]

@pytest.mark.asyncio
async def test_continuous_trip_merge_leave_and_old_fields_self_read(trip_execution):
 s=trip_execution;await s.trip();await s.trip(start_time='11:00',end_time='14:00');await s.approved('leave',start_date='2026-11-03',end_date='2026-11-03',start_time='14:00',end_time='15:00',days='.125')
 good(await s.xrecalc());baseline=originals(await daily(s));row=await created(s);assert row['state']=='draft' and all(d.trip_minutes is None for d in await daily(s))
 row=await enabled(s,row);assert row['state']=='enabled' and (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,3)))[1]
 good(await s.xrecalc());rows=await daily(s);assert [d.trip_minutes for d in rows]==[360,240] and originals(rows)==baseline and all(d.is_missing_punch for d in rows)
 assert [d.trip_basis['calculation']['candidate_minutes'] for d in rows]==[420,240]
 assert not (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,3)))[1]
 detail=good(await s.client.get(f'/api/v1/attendance/records/{rows[0].id}/detail'));assert detail['record']['trip_basis']['rule_version_id']==s.treview.id
 own=good(await s.client.get('/api/v1/my/attendance/summary?period=2026-11'));assert [d['trip_minutes'] for d in own['days']]==[360,240] and 'trip_basis' not in own['days'][0] and own['summary']['worked_days']==0
 before=deepcopy([d.trip_basis for d in rows]);good(await s.xrecalc());assert [d.trip_basis for d in await daily(s)]==before
 s.set_scope('company', permissions=frozenset({'attendance:read'}))
 limited=good(await s.client.get(f'/api/v1/attendance/records/{rows[1].id}/detail'))
 assert limited['leaves']==[]
 shown=limited['record']['trip_basis']
 assert shown['coverage']=={'deducted_leave_minutes':before[1]['coverage']['deducted_leave_minutes']}
 assert shown['calculation']['candidate_minutes']==240 and [d.trip_basis for d in await daily(s)]==before

@pytest.mark.asyncio
@pytest.mark.parametrize('last,end,expected',[('2026-11-03','00:00',[360,0]),('2026-11-03','15:00',[360,300]),('2026-11-02','11:00',[60,0])])
async def test_midnight_and_daily_window_same_reference(trip_execution,last,end,expected):
 s=trip_execution;await s.trip(end_date=last,end_time=end);await enabled(s,await created(s));good(await s.xrecalc());rows=await daily(s);assert [d.trip_minutes for d in rows]==expected
 before=deepcopy(rows[1].trip_basis);good(await s.xrecalc(start='2026-11-03'));assert (await daily(s))[1].trip_basis==before

@pytest.mark.asyncio
async def test_cancel_then_reliable_zero_pause_and_exact_replacement(trip_execution):
 s=trip_execution;iid=await s.trip();old=await enabled(s,await created(s));good(await s.xrecalc());before=deepcopy([r.trip_basis for r in await daily(s)])
 stopped=await enabled(s,old,'stopped');r=await s.xrecalc();assert r.status_code==404 and '已暂停' in r.text and [d.trip_basis for d in await daily(s)]==before
 other=await created(s,name='另一个草稿');assert (await s.xaction(other)).status_code==409
 new=await enabled(s,await created(s,name='明确接替',replaces_id=old['id']));assert (await s.xaction(old)).status_code==409
 row=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid));good(await s.client.post(f'/api/v1/attendance/public-outing-records/{row.id}/cancel',json=dict(reason='验证取消')))
 good(await s.xrecalc());assert [d.trip_minutes for d in await daily(s)]==[0,0] and all(d.trip_basis['event_id']==new['last_event_id'] for d in await daily(s))

@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['source','plan_stop','missing_neighbor','receipt','outing_overlap','tampered_daily'])
async def test_stale_or_unknown_preserves_old_result(trip_execution,damage):
 s=trip_execution;iid=await s.trip();row=await enabled(s,await created(s));good(await s.xrecalc());before=deepcopy([d.trip_basis for d in await daily(s)])
 if damage=='source':s.trip_source.step_minutes=15;await s.db.commit()
 elif damage=='plan_stop':good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{s.tplan['id']}/stopped",json=dict(expected_digest=s.tplan['digest'],expected_event_id=s.tplan['event_id'])))
 elif damage=='missing_neighbor':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==date(2026,11,1)));await s.db.commit()
 elif damage=='receipt':
  from app.models.approval import PublicOutingApprovalEffect
  receipt=await s.db.get(PublicOutingApprovalEffect,iid);receipt.payload_hash='0'*64;await s.db.commit()
 elif damage=='outing_overlap':await s.approved('outing',start_time='10:00',end_time='11:00')
 else:
  (await daily(s))[0].trip_minutes=999;await s.db.commit()
 assert (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,3)))[1]
 own=good(await s.client.get('/api/v1/my/attendance/summary?period=2026-11'));assert any(d['needs_recalculation'] for d in own['days'])
 if damage=='tampered_daily':good(await s.xrecalc());assert (await daily(s))[0].trip_minutes==360
 else:
  assert (await s.xrecalc()).status_code==404 and [d.trip_basis for d in await daily(s)]==before
  assert (await s.xaction(row,'stopped')).status_code==200

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[dict(punch_required=True),dict(count_rest_days=True),dict(min_minutes=400,max_minutes=300),dict(kind='outing')])
async def test_flags_and_parameter_versions_are_not_guessed(trip_execution,patch):
 s=trip_execution
 for k,v in patch.items():setattr(s.trip_source,k,v)
 await s.db.commit();v,_=await reviews.save(s.db,s.trip_source.id,reviews.digest(reviews.snapshot(s.trip_source)),[s.eid],date(2026,11,1),date(2026,12,2),s.actor);await s.db.commit()
 assert (await s.xcreate(rule_version_id=v.id,expected_rule_digest=v.digest)).status_code==422

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[dict(employee_ids=[]),dict(employee_ids=[True]),dict(employee_ids=[9999999]),dict(day_event_id=0),dict(day_event_id=99999),dict(expected_rule_digest='0'*64),dict(expected_day_digest='0'*64),dict(name=' '),dict(end_date='2026-12-30')])
async def test_scope_and_identity_refused_without_partial_save(trip_execution,patch):
 s=trip_execution;assert (await s.xcreate(**patch)).status_code==422;assert await s.db.scalar(select(func.count()).select_from(TripExecutionVersion))==0

@pytest.mark.asyncio
async def test_locked_enable_stop_recalc_and_staff_forbidden(trip_execution):
 s=trip_execution;row=await created(s);lock=good(await s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='锁定出差验证',employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03',reason='验证锁定')),201)
 assert (await s.xaction(row)).status_code==409
 good(await s.client.post(f"/api/v1/attendance/settings/period-locks/{lock['id']}/unlock",json=dict(expected_event_id=lock['event_id'],reason='验证解锁')));row=await enabled(s,row)
 lock=good(await s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='锁定已启用出差',employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03',reason='保护')),201)
 assert (await s.xaction(row,'stopped')).status_code==409 and (await s.xrecalc()).json()["computed_days"]==0
 p=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(p,is_super=False,permission_codes=frozenset({'portal:access','attendance:read'}),scopes=(('self',frozenset()),))
 assert (await s.client.get(BASE)).status_code==403 and (await s.xcreate()).status_code==403

@pytest.mark.asyncio
@pytest.mark.parametrize('first',['outing','trip'])
async def test_cross_kind_enabled_and_paused_ranges_refuse_each_other(trip_execution,first):
 s=trip_execution
 # 原外出预览草稿独立启用，出差和外出使用各自固定核对版本。
 src=await s.db.get(OutingRule,s.preview_body['source_id']);src.punch_required=False;src.count_rest_days=False;src.min_minutes=None;src.max_minutes=None;await s.db.commit()
 v,_=await reviews.save(s.db,src.id,reviews.digest(reviews.snapshot(src)),[s.eid],date(2026,11,2),date(2026,11,3),s.actor);await s.db.commit()
 plans=(await s.client.get('/api/v1/attendance/settings/day-policies')).json();p=next(p for p in plans if p['id']==s.preview_body['version_id']);p=good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/enabled",json=dict(expected_digest=p['digest'],expected_event_id=0)))
 outbase='/api/v1/attendance/outing-execution';body=s.xbody|dict(name='外出互斥方案',rule_version_id=v.id,expected_rule_digest=v.digest,day_version_id=p['id'],expected_day_digest=p['digest'],day_event_id=p['event_id'])
 o=good(await s.client.post(outbase,json=body),201);t=await created(s)
 async def act(base,row,kind='enabled'):return await s.client.post(f"{base}/{row['id']}/actions",json=dict(checksum=row['digest'],expected_event_id=row['last_event_id'],action=kind,reason='互斥核对'))
 a,b=(outbase,o),(BASE,t)
 if first=='trip':a,b=b,a
 row=good(await act(*a));assert (await act(*b)).status_code==409
 row=good(await act(a[0],row,'stopped'));assert (await act(*b)).status_code==409
 assert await s.db.scalar(select(func.count()).select_from(TripExecutionEvent)) + await s.db.scalar(select(func.count()).select_from(OutingExecutionEvent))==2

@pytest.mark.asyncio
@pytest.mark.parametrize('maximum,want',[(None,420),(0,0)])
async def test_empty_and_zero_caps_distinct(trip_execution,maximum,want):
 s=trip_execution;await s.trip();src=s.trip_source;src.min_minutes=None;src.step_minutes=None;src.max_minutes=maximum;await s.db.commit()
 v,_=await reviews.save(s.db,src.id,reviews.digest(reviews.snapshot(src)),[s.eid],date(2026,11,1),date(2026,12,2),s.actor);await s.db.commit()
 await enabled(s,await created(s,rule_version_id=v.id,expected_rule_digest=v.digest));good(await s.xrecalc());assert (await daily(s))[0].trip_minutes==want

@pytest.mark.asyncio
async def test_other_person_unknown_does_not_poison_separate_person_version(trip_execution):
 s=trip_execution;await enabled(s,await created(s));good(await s.xrecalc())
 eid=s.people[1].id;v,_=await reviews.save(s.db,s.trip_source.id,reviews.digest(reviews.snapshot(s.trip_source)),[eid],date(2026,11,1),date(2026,12,2),s.actor);await s.db.commit()
 row=await created(s,name='另一员工',employee_ids=[eid],rule_version_id=v.id,expected_rule_digest=v.digest)
 assert (await s.xaction(row)).status_code==409;good(await s.xrecalc());assert [d.trip_minutes for d in await daily(s)]==[0,0]

@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['trip_first','outing_first','rule_write'])
async def test_real_cross_kind_or_rule_write_lock_wait(scenario,hr_rule_client):
 import asyncio,secrets,json
 from sqlalchemy import text
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.core.config import get_settings
 from app.models.system import Department,Employee
 from app.models.attendance import AttendanceShift
 from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
 from app.models.public_outing_version import PublicOutingRuleVersion
 from app.services import outing_execution
 from app.services.rule_versions import digest
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);prefix='trip-lock-'+secrets.token_hex(5)
 release=asyncio.Event();ready=asyncio.Event();started=asyncio.Event();cleanup={'sources':[],'reviews':[],'days':[],'plans':[]};pids={};rows={}
 services={'trip':service,'outing':outing_execution}
 try:
  async with factory() as db:
   dept=Department(code=prefix,name='合成互斥部门',level=1,status='active');db.add(dept);await db.flush();cleanup['dept']=dept.id
   emp=Employee(employee_no=prefix,name='合成互斥员工',department_id=dept.id,status='active');db.add(emp);await db.flush();cleanup['emp']=emp.id
   shift=AttendanceShift(code=prefix,name='合成白班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush();cleanup['shift']=shift.id
   db.add_all([ShiftSchedule(employee_id=emp.id,work_date=date(2026,11,d),shift_id=shift.id) for d in (1,2,3)]);await db.flush()
   for kind,scene in [('trip','business_trip'),('outing','outing')]:
    src=OutingRule(name=prefix+kind,kind=kind,scope_type='employee',scope_values=json.dumps([emp.id]),status='active',punch_required=False,count_rest_days=False);db.add(src);await db.flush();cleanup['sources'].append(src.id)
    review,_=await reviews.save(db,src.id,digest(reviews.snapshot(src)),[emp.id],date(2026,11,2),date(2026,11,2),1);cleanup['reviews'].append(review.id)
    value=dict(DEFAULTS,name=prefix+kind,scenario=scene,method='schedule_day',scope_type='employee',scope_values=[emp.id]);p=AttendanceDayPlan(scenario=scene,created_by=1);db.add(p);await db.flush();cleanup['plans'].append(p.id)
    v=AttendanceDayVersion(plan_id=p.id,version=1,effective_from=date(2026,11,2),effective_to=date(2026,11,2),snapshot=value,digest=digest(value),created_by=1);db.add(v);await db.flush();cleanup['days'].append(v.id)
    ev=AttendanceDayEvent(version_id=v.id,action='enabled',actor_id=1);db.add(ev);await db.flush()
    r,_=await services[kind].save(db,name=prefix+kind,rule_version_id=review.id,expected_rule_digest=review.digest,day_version_id=v.id,expected_day_digest=v.digest,day_event_id=ev.id,employee_ids=[emp.id],start_date=date(2026,11,2),end_date=date(2026,11,2),replaces_id=None,actor=1);rows[kind]=(r.id,r.digest)
   await db.commit()
  first_kind='outing' if scenario=='outing_first' else 'trip';second_kind='trip' if first_kind=='outing' else 'outing'
  if scenario=='rule_write':rule_client,rule_path=await hr_rule_client(cleanup['sources'][0],pids,started)
  async def first():
   async with factory() as db:
    rid,checksum=rows[first_kind];await services[first_kind].action(db,version_id=rid,checksum=checksum,expected_event_id=0,action='enabled',reason='先行核对',actor=1)
    if scenario=='rule_write':assert (await service.context(db,[cleanup['emp']],date(2026,11,2),date(2026,11,2)))[(cleanup['emp'],date(2026,11,2))]['minutes']==0
    ready.set();await release.wait();await db.commit()
  async def second():
   if scenario=='rule_write':
    response=await rule_client.put(rule_path,json=dict(name=prefix+'trip',kind='trip',scope_type='employee',scope_values=[cleanup['emp']],punch_required=False,count_rest_days=False,max_minutes=60));assert response.status_code==200,response.text
   else:
    async with factory() as db:
     pids['second']=await db.scalar(text('select pg_backend_pid()'));started.set()
     rid,checksum=rows[second_kind]
     with pytest.raises(ValueError,match='另一类公出'):
      await services[second_kind].action(db,version_id=rid,checksum=checksum,expected_event_id=0,action='enabled',reason='后行互斥核对',actor=1)
     await db.rollback()
  task1=asyncio.create_task(first());await asyncio.wait_for(ready.wait(),10);task2=asyncio.create_task(second());await asyncio.wait_for(started.wait(),10)
  observed=False
  async with factory() as db:
   for _ in range(200):
    if await db.scalar(text("select count(*) from pg_stat_activity where pid=:pid and wait_event_type='Lock'"),{'pid':pids['second']}):observed=True;break
    await asyncio.sleep(.025)
  assert observed and not task2.done();release.set();await asyncio.wait_for(asyncio.gather(task1,task2),20)
  async with factory() as db:
   counts=[await db.scalar(select(func.count()).select_from(model).where(model.version_id==rows[k][0])) for model,k in [(TripExecutionEvent,'trip'),(OutingExecutionEvent,'outing')]];assert sum(counts)==1
   if scenario=='rule_write':assert 'error' in (await service.context(db,[cleanup['emp']],date(2026,11,2),date(2026,11,2)))[(cleanup['emp'],date(2026,11,2))]
  print(json.dumps(dict(proof='TRIP_EXECUTION_LOCK_WAIT',scenario=scenario,wait_event_type='Lock',enabled_events=sum(counts))))
 finally:
  release.set()
  for task in (locals().get('task1'),locals().get('task2')):
   if task and not task.done():task.cancel()
  async with factory() as db:
   for k,event_model,version_model in [('trip',TripExecutionEvent,TripExecutionVersion),('outing',OutingExecutionEvent,OutingExecutionVersion)]:
    if k in rows:await db.execute(delete(event_model).where(event_model.version_id==rows[k][0]));await db.execute(delete(version_model).where(version_model.id==rows[k][0]))
   if cleanup['reviews']:await db.execute(delete(PublicOutingRuleVersion).where(PublicOutingRuleVersion.id.in_(cleanup['reviews'])))
   if cleanup['days']:await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id.in_(cleanup['days'])));await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.id.in_(cleanup['days'])))
   if cleanup['plans']:await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id.in_(cleanup['plans'])))
   if cleanup['sources']:await db.execute(delete(OutingRule).where(OutingRule.id.in_(cleanup['sources'])))
   if cleanup.get('emp'):await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==cleanup['emp']));await db.execute(delete(Employee).where(Employee.id==cleanup['emp']))
   if cleanup.get('shift'):await db.execute(delete(AttendanceShift).where(AttendanceShift.id==cleanup['shift']))
   if cleanup.get('dept'):await db.execute(delete(Department).where(Department.id==cleanup['dept']))
   await db.commit()
  await engine.dispose()

@pytest.mark.asyncio
@pytest.mark.parametrize('method',['natural_split','start_day'])
async def test_only_schedule_day_is_newly_supported(trip_execution,method):
 s=trip_execution;catalog=good(await s.client.get('/api/v1/attendance/settings/day-policies/catalog'));scene=next(v for v in catalog['scenes'] if v['key']=='business_trip');assert scene['consumer_supported'] and scene['supported_methods']==['schedule_day']
 p=good(await s.client.post('/api/v1/attendance/settings/day-policies',json=dict(DEFAULTS,name='仅存草稿的其他出差归属',scenario='business_trip',method=method,scope_type='employee',scope_values=[s.eid],effective_from='2026-11-02',effective_to='2026-11-03')),201)
 assert not p['consumer_supported'];assert (await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/enabled",json=dict(expected_digest=p['digest'],expected_event_id=0))).status_code==404

@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['employee_scope','date_scope'])
async def test_corrupt_published_scope_must_not_clear_old_trip_basis(trip_execution,damage):
 s=trip_execution;await s.trip();row=await enabled(s,await created(s));good(await s.xrecalc())
 before=deepcopy([(d.trip_minutes,d.trip_basis) for d in await daily(s)])
 v=await s.db.get(TripExecutionVersion,row['id'])
 if damage=='employee_scope':v.employee_ids=['unverified-id']
 else:v.start_date=date(2026,12,1);v.end_date=date(2026,12,2)
 await s.db.commit()
 assert (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,3)))[1]
 assert (await s.xrecalc()).status_code==404
 assert [(d.trip_minutes,d.trip_basis) for d in await daily(s)]==before
