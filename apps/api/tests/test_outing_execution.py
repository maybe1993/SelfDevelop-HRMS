"""外出单列分钟：正常API启停与真实日报事务；不放宽缺卡或出勤。"""
from datetime import date
from dataclasses import replace
from copy import deepcopy
import pytest,pytest_asyncio
from sqlalchemy import select,func,delete
from app.main import app
from app.api.deps import get_current_principal
from app.models.attendance import DailyAttendance,OutingRule,ShiftSchedule,AttendanceSpecial
from app.models.outing_execution import OutingExecutionVersion,OutingExecutionEvent
from app.services import public_outing_versions as reviews,outing_execution as service
from app.services.attendance_freshness import status
from tests.test_public_outing_minute_trial import minute_sample,version_preview,preview_sample,public,completion,requests_sample,sample
BASE='/api/v1/attendance/outing-execution'

@pytest_asyncio.fixture
async def execution(minute_sample):
 s=minute_sample;s.eid=s.people[0].id;src=s.minute_source;src.punch_required=False;src.count_rest_days=False;await s.db.commit()
 v,_=await reviews.save(s.db,src.id,reviews.digest(reviews.snapshot(src)),[s.eid],date(2026,11,2),date(2026,11,2),s.actor);await s.db.commit()
 plans=(await s.client.get('/api/v1/attendance/settings/day-policies')).json();plan=next(p for p in plans if p['id']==s.mbody['day_version_id'])
 r=await s.client.post(f"/api/v1/attendance/settings/day-policies/{plan['id']}/enabled",json=dict(expected_digest=plan['digest'],expected_event_id=0));assert r.status_code==200,r.text;plan=r.json()
 s.eid=s.people[0].id
 s.ebody=dict(name='隔离外出单列',replaces_id=None,rule_version_id=v.id,expected_rule_digest=v.digest,day_version_id=plan['id'],expected_day_digest=plan['digest'],day_event_id=plan['event_id'],employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-02')
 async def create(**kw):return await s.client.post(BASE,json=s.ebody|kw)
 async def recalc(ids=None,start='2026-11-02',end='2026-11-02'):
  return await s.client.post('/api/v1/attendance/calculate',json=dict(employee_ids=ids or [s.eid],start_date=start,end_date=end,use_schedule=True))
 async def action(row,kind='enabled',**kw):return await s.client.post(f"{BASE}/{row['id']}/actions",json=dict(checksum=row['digest'],expected_event_id=row['last_event_id'],action=kind,reason='隔离验证')|kw)
 s.ecreate=create;s.erecalc=recalc;s.eaction=action;s.eplan=plan;s.ereview=v;yield s

async def created(s,**kw):
 r=await s.ecreate(**kw);assert r.status_code==201,r.text;return r.json()
async def acted(s,row,kind='enabled',**kw):
 r=await s.eaction(row,kind,**kw);assert r.status_code==200,r.text;return r.json()
async def daily(s):return await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,11,2)).execution_options(populate_existing=True))
def original(row):return {c.name:getattr(row,c.name) for c in DailyAttendance.__table__.columns if c.name not in ('outing_minutes','outing_basis','input_signature','calculated_at','updated_at')}

@pytest.mark.asyncio
async def test_fixed_version_daily_basis_keeps_old_fields_and_self_only(execution):
 s=execution;await s.approved();await s.approved('leave',start_time='14:00',end_time='15:00',days='.125')
 r=await s.erecalc();assert r.status_code==200,r.text;old=await daily(s);baseline=original(old);assert old.outing_minutes is None and old.outing_basis is None
 row=await created(s);assert row['state']=='draft';assert (await daily(s)).outing_minutes is None
 row=await acted(s,row);assert row['state']=='enabled';assert (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,2)))[1]
 r=await s.erecalc();assert r.status_code==200,r.text;d=await daily(s);assert d.outing_minutes==90 and original(d)==baseline and d.is_missing_punch
 b=d.outing_basis;assert b['calculation']['candidate_minutes']==180 and b['coverage']['deducted_leave_minutes']==60 and b['rule_version_id']==s.ereview.id
 assert not (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,2)))[1]
 detail=await s.client.get(f'/api/v1/attendance/records/{d.id}/detail');assert detail.status_code==200 and detail.json()['record']['outing_minutes']==90,detail.text
 own=await s.client.get('/api/v1/my/attendance/summary?period=2026-11');assert own.status_code==200 and own.json()['days'][0]['outing_minutes']==90,own.text
 assert 'outing_basis' not in own.json()['days'][0] and own.json()['summary']['worked_days']==0
 before=deepcopy(d.outing_basis);r=await s.erecalc();assert r.status_code==200 and (await daily(s)).outing_basis==before
 s.set_scope('company', permissions=frozenset({'attendance:read'}))
 limited=await s.client.get(f'/api/v1/attendance/records/{d.id}/detail')
 assert limited.status_code==200 and limited.json()['leaves']==[]
 shown=limited.json()['record']['outing_basis']
 assert shown['coverage']=={'deducted_leave_minutes':60} and shown['calculation']['trial_minutes']==90
 assert (await daily(s)).outing_basis==before

@pytest.mark.asyncio
async def test_pause_no_fallback_and_restore_changes_event(execution):
 s=execution;await s.approved();row=await acted(s,await created(s));assert (await s.erecalc()).status_code==200;d=await daily(s);before=deepcopy(d.outing_basis)
 stopped=await acted(s,row,'stopped');r=await s.erecalc();assert r.status_code==404 and '已暂停' in r.text and (await daily(s)).outing_basis==before
 resumed=await acted(s,stopped);assert resumed['last_event_id']!=row['last_event_id'];assert (await s.erecalc()).status_code==200 and (await daily(s)).outing_basis['event_id']==resumed['last_event_id']
 assert (await s.eaction(row)).status_code==409  # 更早的旧事件不得覆盖后来启停。

@pytest.mark.asyncio
async def test_cancel_source_marks_old_daily_and_recalc_reliable_zero(execution):
 s=execution;iid=await s.approved();await acted(s,await created(s));assert (await s.erecalc()).status_code==200
 sp=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid));r=await s.client.post(f'/api/v1/attendance/public-outing-records/{sp.id}/cancel',json={'reason':'取消验证'});assert r.status_code==200,r.text
 assert (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,2)))[1]
 assert (await s.erecalc()).status_code==200;d=await daily(s);assert d.outing_minutes==0 and d.outing_basis['coverage']['sources'][0]['status']=='cancelled'

@pytest.mark.asyncio
async def test_exact_replacement_and_no_old_revival(execution):
 s=execution;old=await acted(s,await created(s))
 new=await created(s,name='明确接替',replaces_id=old['id']);assert new['state']=='draft'
 new=await acted(s,new);rows=(await s.client.get(BASE)).json();assert next(r for r in rows if r['id']==old['id'])['state']=='replaced'
 assert (await s.eaction(old,'stopped')).status_code==409
 paused=await acted(s,new,'stopped');assert (await s.erecalc()).status_code==404
 assert (await s.eaction(old)).status_code==409
 assert (await s.ecreate(name='错位接替',replaces_id=new['id'],start_date='2026-11-01')).status_code==422


@pytest.mark.asyncio
async def test_overlapping_other_source_or_paused_scope_is_not_a_default(execution):
 s=execution;old=await acted(s,await created(s));await acted(s,old,'stopped');other=await created(s,name='未声明接替')
 assert (await s.eaction(other)).status_code==409
 assert await s.db.scalar(select(func.count()).select_from(OutingExecutionEvent))==2

@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['source','plan_stop','plan_reenable','missing_neighbor','bad_receipt'])
async def test_changes_preserve_old_daily_and_require_review(execution,damage):
 s=execution;iid=await s.approved();row=await acted(s,await created(s));assert (await s.erecalc()).status_code==200;before=deepcopy((await daily(s)).outing_basis)
 if damage=='source':s.minute_source.step_minutes=30;await s.db.commit()
 elif damage.startswith('plan'):
  p=s.eplan;r=await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/stopped",json=dict(expected_digest=p['digest'],expected_event_id=p['event_id']));assert r.status_code==200,r.text
  if damage=='plan_reenable':
   p=r.json();r=await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/enabled",json=dict(expected_digest=p['digest'],expected_event_id=p['event_id']));assert r.status_code==200,r.text
 elif damage=='missing_neighbor':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==date(2026,11,1)));await s.db.commit()
 else:
  from app.models.approval import PublicOutingApprovalEffect
  receipt=await s.db.get(PublicOutingApprovalEffect,iid);receipt.payload_hash='0'*64;await s.db.commit()
 assert (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,2)))[1]
 r=await s.erecalc();assert r.status_code==404 and (await daily(s)).outing_basis==before,r.text
 assert (await s.eaction(row,'stopped')).status_code==200  # 坏来源不阻止有原因暂停。

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[dict(employee_ids=[]),dict(employee_ids=[True]),dict(day_event_id=0),dict(day_event_id=99999),dict(expected_rule_digest='0'*64),dict(expected_day_digest='0'*64),dict(name=' '),dict(start_date='2026-11-03'),dict(end_date='2026-12-30')])
async def test_bad_create_wholly_refused(execution,patch):
 s=execution;r=await s.ecreate(**patch);assert r.status_code==422,r.text;assert await s.db.scalar(select(func.count()).select_from(OutingExecutionVersion))==0

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[dict(punch_required=True),dict(count_rest_days=True),dict(min_minutes=110,max_minutes=100),dict(kind='trip')])
async def test_unsupported_fixed_flags_refuse_save(execution,patch):
 s=execution;src=s.minute_source
 for k,v in patch.items():setattr(src,k,v)
 await s.db.commit();v,_=await reviews.save(s.db,src.id,reviews.digest(reviews.snapshot(src)),[s.eid],date(2026,11,2),date(2026,11,2),s.actor);await s.db.commit()
 assert (await s.ecreate(rule_version_id=v.id,expected_rule_digest=v.digest)).status_code==422

@pytest.mark.asyncio
async def test_lock_protects_enable_pause_and_recalc(execution):
 s=execution;row=await created(s)
 lock=await s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='锁定外出测试',employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-02',reason='验证锁定'));assert lock.status_code==201,lock.text
 assert (await s.eaction(row)).status_code==409
 data=lock.json();r=await s.client.post(f"/api/v1/attendance/settings/period-locks/{data['id']}/unlock",json=dict(expected_event_id=data['event_id'],reason='解锁验证'));assert r.status_code==200,r.text
 row=await acted(s,row)
 lock=await s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='再次锁定外出',employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-02',reason='验证暂停保护'));assert lock.status_code==201,lock.text
 assert (await s.eaction(row,'stopped')).status_code==409 and (await s.erecalc()).json()["computed_days"]==0

@pytest.mark.asyncio
async def test_management_permission_and_required_reason(execution):
 s=execution;row=await created(s);assert (await s.eaction(row,reason=' ')).status_code==409
 p=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(p,is_super=False,permission_codes=frozenset({'portal:access','attendance:read'}),scopes=(('self',frozenset()),))
 assert (await s.client.get(BASE)).status_code==403 and (await s.ecreate()).status_code==403 and (await s.eaction(row)).status_code==403

@pytest.mark.asyncio
async def test_corrupted_stored_daily_basis_requires_recalculation(execution):
 s=execution;await s.approved();await acted(s,await created(s));assert (await s.erecalc()).status_code==200
 d=await daily(s);d.outing_minutes=999;await s.db.commit()
 assert (await status(s.db,[s.eid],date(2026,11,2),date(2026,11,2)))[1]
 detail=await s.client.get(f'/api/v1/attendance/records/{d.id}/detail');assert detail.status_code==200 and detail.json()['record']['needs_recalculation']
 assert (await s.erecalc()).status_code==200 and (await daily(s)).outing_minutes==90

@pytest.mark.asyncio
async def test_zero_unset_and_source_revision_replacement(execution):
 s=execution;await s.approved();row=await acted(s,await created(s));assert (await s.erecalc()).status_code==200
 for maximum,expected in [(0,0),(None,240)]:
  src=s.minute_source;src.min_minutes=None;src.step_minutes=None;src.max_minutes=maximum;await s.db.commit()
  v,_=await reviews.save(s.db,src.id,reviews.digest(reviews.snapshot(src)),[s.eid],date(2026,11,2),date(2026,11,2),s.actor);await s.db.commit()
  new=await created(s,name='明确参数'+str(maximum),rule_version_id=v.id,expected_rule_digest=v.digest,replaces_id=row['id'])
  row=await acted(s,new);assert (await s.erecalc()).status_code==200 and (await daily(s)).outing_minutes==expected

@pytest.mark.asyncio
async def test_queries_use_stable_full_binding_signature(execution):
 s=execution;await s.approved();await acted(s,await created(s))
 from app.services.attendance_inputs import signatures
 one=(await signatures(s.db,[s.eid],date(2026,11,2),date(2026,11,2)))[0]
 window=(await signatures(s.db,[s.eid,s.people[1].id],date(2026,11,1),date(2026,11,3)))[0]
 assert one[(s.eid,date(2026,11,2))]==window[(s.eid,date(2026,11,2))]

@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['stale_stop','conflicting_enable'])
async def test_real_transaction_wait_preserves_one_enabled_scheme(scenario):
 import asyncio,secrets,json
 from sqlalchemy import text
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.core.config import get_settings
 from app.models.system import Department,Employee
 from app.models.attendance import AttendanceShift
 from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
 from app.services import day_policy_rules
 from app.services.attendance_freshness import lock_sources
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);prefix='outing-lock-'+secrets.token_hex(5)
 cleanup={};release=asyncio.Event();ready=asyncio.Event();second_started=asyncio.Event();pids={}
 try:
  async with factory() as db:
   dept=Department(code=prefix,name='外出锁等待合成部门',level=1,status='active');db.add(dept);await db.flush();cleanup['dept']=dept.id
   emp=Employee(employee_no=prefix,name='锁等待合成员工',department_id=dept.id,status='active');db.add(emp);await db.flush();cleanup['emp']=emp.id
   source=OutingRule(name=prefix,kind='outing',scope_type='employee',scope_values=json.dumps([emp.id]),status='active',punch_required=False,count_rest_days=False,min_minutes=None,step_minutes=None,max_minutes=None);db.add(source);await db.flush();cleanup['source']=source.id
   review,_=await reviews.save(db,source.id,reviews.digest(reviews.snapshot(source)),[emp.id],date(2026,11,2),date(2026,11,2),1);cleanup['review']=review.id
   value=dict(day_policy_rules.DEFAULTS,name=prefix,scenario='outing',method='schedule_day',scope_type='employee',scope_values=[emp.id]);plan=AttendanceDayPlan(scenario='outing',created_by=1);db.add(plan);await db.flush();cleanup['plan']=plan.id
   dv=AttendanceDayVersion(plan_id=plan.id,version=1,effective_from=date(2026,11,2),effective_to=date(2026,11,2),snapshot=value,digest=reviews.digest(value),created_by=1);db.add(dv);await db.flush();cleanup['day']=dv.id
   event=AttendanceDayEvent(version_id=dv.id,action='enabled',actor_id=1);db.add(event);await db.flush()
   shift=AttendanceShift(code=prefix,name='合成白班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush();cleanup['shift']=shift.id
   db.add_all([ShiftSchedule(employee_id=emp.id,work_date=date(2026,11,d),shift_id=shift.id) for d in (1,2,3)]);await db.flush()
   params=dict(rule_version_id=review.id,expected_rule_digest=review.digest,day_version_id=dv.id,expected_day_digest=dv.digest,day_event_id=event.id,employee_ids=[emp.id],start_date=date(2026,11,2),end_date=date(2026,11,2),replaces_id=None,actor=1)
   row,_=await service.save(db,name='第一个方案',**params);other,_=await service.save(db,name='冲突方案',**params);cleanup['versions']=[row.id,other.id];a=(row.id,row.digest);b=(other.id,other.digest);await db.commit()
  async def first():
   async with factory() as db:
    await lock_sources(db);await service.action(db,version_id=a[0],checksum=a[1],expected_event_id=0,action='enabled',reason='先行启用',actor=1);ready.set();await release.wait();await db.commit()
  async def second():
   async with factory() as db:
    pids['second']=await db.scalar(text('select pg_backend_pid()'));second_started.set()
    target=a if scenario=='stale_stop' else b
    with pytest.raises(ValueError,match='状态已变化|已有外出计时方案'):
     await service.action(db,version_id=target[0],checksum=target[1],expected_event_id=0,action='stopped' if scenario=='stale_stop' else 'enabled',reason='并发核对',actor=1)
    await db.rollback()
  task1=asyncio.create_task(first());await asyncio.wait_for(ready.wait(),10);task2=asyncio.create_task(second());await asyncio.wait_for(second_started.wait(),10)
  observed=False
  async with factory() as db:
   for _ in range(200):
    if await db.scalar(text("select count(*) from pg_stat_activity where pid=:pid and wait_event_type='Lock'"),{'pid':pids['second']}):observed=True;break
    await asyncio.sleep(.025)
  assert observed and not task2.done();release.set();await asyncio.wait_for(asyncio.gather(task1,task2),15)
  async with factory() as db:
   rows,events,latest=await service.load(db);own=[e for e in events if e.version_id in cleanup['versions']];assert len(own)==1 and own[0].version_id==a[0] and own[0].action=='enabled'
  print(json.dumps(dict(proof='OUTING_EXECUTION_LOCK_WAIT',scenario=scenario,wait_event_type='Lock',enabled_events=1)))
 finally:
  release.set()
  for task in (locals().get('task1'),locals().get('task2')):
   if task and not task.done():task.cancel()
  async with factory() as db:
   if cleanup.get('versions'):
    await db.execute(delete(OutingExecutionEvent).where(OutingExecutionEvent.version_id.in_(cleanup['versions'])));await db.execute(delete(OutingExecutionVersion).where(OutingExecutionVersion.id.in_(cleanup['versions'])))
   if cleanup.get('review'):
    from app.models.public_outing_version import PublicOutingRuleVersion
    await db.execute(delete(PublicOutingRuleVersion).where(PublicOutingRuleVersion.id==cleanup['review']))
   if cleanup.get('day'):await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id==cleanup['day']));await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.id==cleanup['day']))
   if cleanup.get('plan'):await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id==cleanup['plan']))
   if cleanup.get('source'):await db.execute(delete(OutingRule).where(OutingRule.id==cleanup['source']))
   if cleanup.get('emp'):await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==cleanup['emp']));await db.execute(delete(Employee).where(Employee.id==cleanup['emp']))
   if cleanup.get('shift'):await db.execute(delete(AttendanceShift).where(AttendanceShift.id==cleanup['shift']))
   if cleanup.get('dept'):await db.execute(delete(Department).where(Department.id==cleanup['dept']))
   await db.commit()
  await engine.dispose()

@pytest.mark.asyncio
async def test_existing_punch_work_and_early_leave_are_preserved_in_self_view(execution):
 s=execution;await s.approved()
 from app.models.attendance import PunchRecord
 s.db.add_all([PunchRecord(employee_id=s.eid,work_date=date(2026,11,2),punch_type=kind,punch_minute=minute,source_system='isolated-outing',external_id=s.prefix+kind,content_hash='a'*64) for kind,minute in [('punch_in',540),('punch_out',900)] ]);await s.db.commit()
 assert (await s.erecalc()).status_code==200;baseline=original(await daily(s));assert baseline['actual_minutes']==300 and baseline['early_leave_minutes']==180
 await acted(s,await created(s));assert (await s.erecalc()).status_code==200;assert original(await daily(s))==baseline
 r=await s.client.get('/api/v1/my/attendance/summary?period=2026-11');assert r.status_code==200,r.text;day=r.json()['days'][0]
 assert day['actual_minutes']==300 and day['early_leave_minutes']==180 and day['outing_minutes']==90 and r.json()['summary']['worked_days']==1
