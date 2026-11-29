"""豁免执行：原卡和额度保留、展示结果、锁定、接替及批量回滚。"""
from datetime import date
from copy import deepcopy
import pytest,pytest_asyncio
from sqlalchemy import select,delete
from app.models.attendance import DailyAttendance,ShiftSchedule,AttendanceMonthSummary,LeaveRecord,LeaveUsage,LeaveQuota
from app.models.exempt_execution import ExemptExecutionVersion,ExemptExecutionEvent
from app.models.attendance_lock import AttendanceLock,AttendanceLockEvent
from app.models.day_policy import AttendanceDayVersion
from app.services.attendance_freshness import status
from app.services import exempt_execution as service
from app.services.exempt_attendance_result import invalid
from tests.test_exempt_full_preview import full,preview_sample,public,completion,requests_sample,sample,business,D
BASE='/api/v1/attendance/exempt-execution'
def good(r,code=200):assert r.status_code==code,r.text;return r.json()
@pytest_asyncio.fixture
async def execution(full):
 s=full;s.eid=s.people[0].id;p=await s.db.get(AttendanceDayVersion,s.full_body['day_version_id'])
 plan=good(await s.client.post(f'/api/v1/attendance/settings/day-policies/{p.id}/enabled',json=dict(expected_digest=p.digest,expected_event_id=0)))
 s.exec_body=dict(name='明确豁免',replaces_id=None,rule_version_id=s.full_version['id'],expected_rule_digest=s.full_version['digest'],day_version_id=p.id,expected_day_digest=p.digest,day_event_id=plan['event_id'],employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03')
 async def create(**kw):return await s.client.post(BASE,json=s.exec_body|kw)
 async def action(row,kind='enabled',**kw):return await s.client.post(f"{BASE}/{row['id']}/actions",json=dict(checksum=row['digest'],expected_event_id=row['last_event_id'],action=kind,reason='核对操作')|kw)
 async def recalc(**kw):return await s.client.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-03',use_schedule=True)|kw)
 s.xcreate=create;s.xaction=action;s.xrecalc=recalc;yield s
async def rows(s):return (await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.work_date).execution_options(populate_existing=True))).all()
def raw(rows):return [{c.name:getattr(r,c.name) for c in DailyAttendance.__table__.columns if c.name not in ('exempt_result','exempt_basis','input_signature','calculated_at','updated_at')} for r in rows]
async def enabled(s,**kw):return good(await s.xaction(good(await s.xcreate(**kw),201)))
@pytest.mark.asyncio
async def test_actual_full_raw_preserved_daily_self_monthly_and_no_quota_change(execution):
 s=execution;await s.approved('leave',start_time='14:00',end_time='15:00',days='.125');good(await s.xrecalc());baseline=raw(await rows(s));usage=await business(s)
 x=await enabled(s);assert x['state']=='enabled';assert (await status(s.db,[s.eid],D,date(2026,11,3)))[1]
 good(await s.xrecalc());r=await rows(s);assert raw(r)==baseline and [d.exempt_result['actual_minutes'] for d in r]==[480,480] and all(not invalid(d) and not d.exempt_result['is_missing_punch'] for d in r);assert not (await status(s.db,[s.eid],D,date(2026,11,3)))[1]
 own=good(await s.client.get('/api/v1/my/attendance/summary?period=2026-11'));assert own['summary']['worked_days']==2 and own['summary']['missing_punch_days']==0 and own['days'][0]['actual_minutes']==0 and own['days'][0]['attendance_result']['actual_minutes']==480
 listing=good(await s.client.get('/api/v1/attendance/records?start_date=2026-11-02&end_date=2026-11-03&exception_only=true'));assert listing['total']==0
 listing=good(await s.client.get('/api/v1/attendance/records?start_date=2026-11-02&end_date=2026-11-03'));assert listing['total']==2 and all(r['attendance_result']['actual_minutes']==480 for r in listing['items'])
 detail=good(await s.client.get(f'/api/v1/attendance/records/{r[0].id}/detail'));assert detail['record']['is_missing_punch'] and detail['record']['attendance_result']['is_full_attendance'] and detail['record']['exempt_basis']['execution_version_id']==x['id']
 # 现有1..8排班必须补日报，月报仍保留原口径并另存处理后的汇总。
 shift_id=await s.db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D))
 s.db.add_all([ShiftSchedule(employee_id=s.eid,work_date=date(2026,11,n),shift_id=shift_id) for n in range(9,31)]);await s.db.commit()
 good(await s.xrecalc(start_date='2026-11-01',end_date='2026-11-30'))
 good(await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-11'))
 m=await s.db.scalar(select(AttendanceMonthSummary).where(AttendanceMonthSummary.employee_id==s.eid));assert float(m.actual_days)==0 and m.exempt_summary['actual_days']==2 and m.missing_punch_days==30 and m.exempt_summary['missing_punch_days']==28
 from app.services.attendance_inputs import month_status
 from app.services.exempt_attendance_result import month_payload
 assert month_payload(m)==m.exempt_summary and await month_status(s.db,m,date(2026,11,1),date(2026,11,30)) is None
 # 请假、额度、审批及工资资料与启用前一致，只有正常重算的日报不同。
 after=await business(s);assert usage[:3]==after[:3] and usage[4:]==after[4:]
 before=deepcopy([r.exempt_basis for r in await rows(s)]);good(await s.xrecalc());assert before==[r.exempt_basis for r in await rows(s)]
@pytest.mark.asyncio
@pytest.mark.parametrize('keys,punch,expected',[([],True,420),(['personal'],True,480),(['personal'],False,60),([],False,0)])
async def test_leave_flags_do_not_change_applications_or_quota(execution,keys,punch,expected):
 s=execution;await s.approved('leave',start_time='14:00',end_time='15:00',days='.125');b=deepcopy(s.full_save);b['policy'].update(punch_exempt=punch,leave_type_keys=keys);v=good(await s.client.post('/api/v1/attendance/exempt-review-versions',json=b),201)
 await enabled(s,rule_version_id=v['id'],expected_rule_digest=v['digest']);before=await business(s);good(await s.xrecalc());r=(await rows(s))[0];assert r.exempt_result['actual_minutes']==expected and r.actual_minutes==0 and r.leave_minutes==60
 assert r.exempt_result['is_missing_punch']==(not punch);after=await business(s);assert before[:3]==after[:3] and before[4:]==after[4:]
@pytest.mark.asyncio
async def test_pause_conflict_replacement_cannot_fall_back(execution):
 s=execution;old=await enabled(s);good(await s.xrecalc());baseline=deepcopy([d.exempt_basis for d in await rows(s)])
 stopped=good(await s.xaction(old,'stopped'));r=await s.xrecalc();assert r.status_code==404 and '已暂停' in r.text and baseline==[d.exempt_basis for d in await rows(s)]
 draft=good(await s.xcreate(name='并列草稿'),201);assert (await s.xaction(draft)).status_code==409
 new=await enabled(s,name='明确接替',replaces_id=old['id']);assert (await s.xaction(old)).status_code==409;good(await s.xrecalc());assert all(d.exempt_basis['execution_version_id']==new['id'] for d in await rows(s))
 assert (await s.xaction(new)).json()['idempotent']
@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['source','catalog','missing_schedule','bad_result','bad_published_range','stopped_day','missing_neighbor'])
async def test_changed_sources_refuse_whole_batch_keep_old(execution,bad):
 s=execution;x=await enabled(s);good(await s.xrecalc());before=deepcopy(await business(s))
 if bad=='source':s.full_source.reason='已变化'
 elif bad=='catalog':
  from app.models.attendance import LeaveType
  t=await s.db.scalar(select(LeaveType).where(LeaveType.key=='personal'));t.name+='变化'
 elif bad=='missing_schedule':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D))
 elif bad=='bad_result':
  r=(await rows(s))[0];r.exempt_result=dict(r.exempt_result,actual_minutes=999);await s.db.commit();assert (await status(s.db,[s.eid],D,D))[1];good(await s.xrecalc());assert (await rows(s))[0].exempt_result['actual_minutes']==480;return
 elif bad=='bad_published_range':
  v=await s.db.get(ExemptExecutionVersion,x['id']);v.employee_ids=[]
 elif bad=='stopped_day':
  good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{s.exec_body['day_version_id']}/stopped",json=dict(expected_digest=s.exec_body['expected_day_digest'],expected_event_id=s.exec_body['day_event_id'])))
 elif bad=='missing_neighbor':
  from app.models.attendance import AttendanceShift
  r=await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D));v=await s.db.get(AttendanceShift,r.shift_id);v.start_minute=1320;v.end_minute=420;v.end_day_offset=1;v.break_start_minute=120;v.break_end_minute=180;await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==date(2026,11,1)))
 await s.db.commit();baseline=await business(s);r=await s.xrecalc();assert r.status_code==404,r.text;assert await business(s)==baseline
@pytest.mark.asyncio
async def test_locked_enable_pause_source_catalog_delete_recalc(execution):
 s=execution;source_id=s.full_source.id;x=await enabled(s);good(await s.xrecalc());lock=AttendanceLock(name='合成锁',employee_ids=[s.eid],start_date=D,end_date=date(2026,11,3),created_by=s.actor,reason='保护');s.db.add(lock);await s.db.flush();s.db.add(AttendanceLockEvent(lock_id=lock.id,action='locked',actor_id=s.actor,reason='保护'));await s.db.commit();before=await business(s)
 assert (await s.xaction(x,'stopped')).status_code==409
 r=await s.client.put(f'/api/v1/attendance/settings/exempts/{source_id}',json=dict(target_type='employee',target_id=s.eid,reason='变化'));assert r.status_code==409,r.text
 assert (await s.client.delete(f'/api/v1/attendance/settings/exempts/{source_id}')).status_code==404
 assert (await s.xrecalc()).json()["computed_days"]==0
 r=await s.client.post('/api/v1/attendance/leave-types',json=dict(key='new_exempt',name='新假别'));assert r.status_code==409,r.text
 assert await business(s)==before
@pytest.mark.asyncio
async def test_legacy_outside_permissions_and_saved_draft_no_writes(execution):
 s=execution;before=await business(s);r=good(await s.xcreate(),201);assert r['state']=='draft' and await business(s)==before
 for patch in [dict(employee_ids=[s.people[1].id]),dict(start_date='2026-10-31'),dict(expected_rule_digest='0'*64),dict(day_event_id=999999)]:assert (await s.xcreate(**patch)).status_code==422
 s.set_scope('self',permissions=frozenset({'portal:access'}));assert (await s.client.get(BASE)).status_code==403 and (await s.xcreate()).status_code==403 and (await s.xaction(r)).status_code==403
@pytest.mark.asyncio
async def test_failure_after_write_rolls_back_and_retry(execution,monkeypatch):
 from app.core.db import get_session
 from app.main import app
 s=execution;original=service.action
 async def guarded():
  try:yield s.db
  except Exception:await s.db.rollback();raise
 app.dependency_overrides[get_session]=guarded
 async def broken(*args,**kw):await original(*args,**kw);raise ValueError('合成落库后失败')
 x=good(await s.xcreate(),201);monkeypatch.setattr(service,'action',broken);assert (await s.xaction(x)).status_code==409;assert not (await s.db.scalars(select(ExemptExecutionEvent))).all();monkeypatch.setattr(service,'action',original);assert (await s.xaction(x)).status_code==200

@pytest.mark.asyncio
async def test_rest_day_zero_no_full_or_auto_overtime(execution):
 from app.models.attendance import AttendanceShift
 s=execution
 shift=AttendanceShift(code=s.prefix+'rest',name='休息',shift_kind='rest',start_minute=0,end_minute=0,status='active');s.db.add(shift);await s.db.flush()
 schedule=await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D));schedule.shift_id=shift.id;await s.db.commit()
 await enabled(s);good(await s.xrecalc());r=(await rows(s))[0];assert r.exempt_result['actual_minutes']==0 and r.exempt_result['rest_day'] and not r.exempt_result['is_full_attendance'];assert r.workday_ot_minutes+r.restday_ot_minutes+r.holiday_ot_minutes==0

def test_card_axis_and_unreliable_long_interval():
 from app.services.exempt_full_preview import candidate
 from app.services.attendance_rules import Shift,ShiftSegment
 from app.services.attendance_calc import PunchRow
 shift=Shift(code='n',name='夜班',segments=(ShiftSegment(1320,1800,'work'),))
 p=dict(punch_exempt=False,leave_type_keys=[])
 r=candidate(D,shift,[PunchRow(D,'punch_in',1320),PunchRow(D,'punch_out',360)],[],p);assert r['candidate_minutes']==480
 with pytest.raises(ValueError,match='打卡区间'):candidate(D,shift,[PunchRow(D,'punch_in',0),PunchRow(D,'punch_out',2879)],[],p)

@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['same_enable','pause_before_context','source_change','period_lock'])
async def test_real_independent_exempt_lock_wait(scenario):
 import asyncio,secrets,json
 from sqlalchemy import text
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.core.config import get_settings
 from app.models.system import Employee,Department
 from app.models.attendance import AttendanceShift,AttendanceExempt,LeaveType
 from app.models.exempt_version import AttendanceExemptVersion
 from app.models.day_policy import AttendanceDayPlan,AttendanceDayEvent
 from app.services import exempt_versions as reviews,day_policies
 from app.services.day_policy_rules import DEFAULTS
 from app.services.attendance_freshness import lock_sources
 from app.services.rule_versions import digest
 from app.api.auth import ApiError
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);key='ed-'+secrets.token_hex(5);c={};release=asyncio.Event();ready=asyncio.Event();started=asyncio.Event();pids={}
 try:
  async with factory() as db:
   d=Department(code=key,name='合成豁免并发部门',level=1,status='active');db.add(d);await db.flush();c['dept']=d.id
   e=Employee(employee_no=key,name='合成豁免并发员工',department_id=d.id,status='active');db.add(e);await db.flush();c['employee']=e.id
   shift=AttendanceShift(code=key,name='合成白班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush();c['shift']=shift.id
   db.add_all([ShiftSchedule(employee_id=e.id,work_date=date(2026,11,n),shift_id=shift.id) for n in (1,2,3)])
   source=AttendanceExempt(target_type='employee',target_id=e.id,reason=key,no_punch_display=False);db.add(source);await db.flush();c['source']=source.id
   cat=await reviews.catalog(db);review,_=await reviews.save(db,source.id,digest(reviews.snapshot(source)),[e.id],D,D,1,dict(punch_exempt=True,leave_type_keys=[t['key'] for t in cat],expected_catalog_digest=digest(cat)));c['review']=review.id
   plan=await day_policies.save(db,plan_id=None,value=dict(DEFAULTS,name=key,scenario='exempt',method='schedule_day',scope_type='employee',scope_values=[e.id]),start=D,end=D,actor=1);c['day']=plan.id;c['plan']=plan.plan_id
   _,de,_=await day_policies.action(db,version_id=plan.id,kind='enabled',checksum=plan.digest,expected=0,actor=1)
   row,_=await service.save(db,name=key,rule_version_id=review.id,expected_rule_digest=review.digest,day_version_id=plan.id,expected_day_digest=plan.digest,day_event_id=de.id,employee_ids=[e.id],start_date=D,end_date=D,replaces_id=None,actor=1);c['version']=row.id;c['digest']=row.digest
   if scenario=='pause_before_context':_,event,_=await service.action(db,version_id=row.id,checksum=row.digest,expected_event_id=0,action='enabled',reason='先启用',actor=1);c['event']=event.id
   await db.commit()
  async def first():
   async with factory() as db:
    if scenario in ('same_enable','pause_before_context'):
     await service.action(db,version_id=c['version'],checksum=c['digest'],expected_event_id=c.get('event',0),action='stopped' if scenario=='pause_before_context' else 'enabled',reason='先行事务',actor=1)
    elif scenario=='source_change':
     v=await db.scalar(select(AttendanceExempt).where(AttendanceExempt.id==c['source']).with_for_update());v.reason='变更来源';await db.flush()
    else:
     await lock_sources(db);v=AttendanceLock(name=key,employee_ids=[c['employee']],start_date=D,end_date=D,created_by=1,reason='先锁定');db.add(v);await db.flush();c['lock']=v.id;db.add(AttendanceLockEvent(lock_id=v.id,action='locked',actor_id=1,reason='先锁定'));await db.flush()
    ready.set();await asyncio.wait_for(release.wait(),20);await db.commit()
  async def second():
   async with factory() as db:
    pids['second']=await db.scalar(text('select pg_backend_pid()'));started.set()
    try:
     if scenario=='pause_before_context':
      await lock_sources(db);value=(await service.context(db,[c['employee']],D,D))[(c['employee'],D)];assert '已暂停' in value['error'];return 'paused'
     _,event,replay=await service.action(db,version_id=c['version'],checksum=c['digest'],expected_event_id=0,action='enabled',reason='后行事务',actor=2);await db.commit();assert replay;return 'replay'
    except ValueError as exc:assert scenario=='source_change' and '变化' in str(exc);await db.rollback();return 'stale'
    except ApiError as exc:assert scenario=='period_lock' and exc.status==409;return 'locked'
  a=asyncio.create_task(first());await asyncio.wait_for(ready.wait(),20);b=asyncio.create_task(second());await asyncio.wait_for(started.wait(),20);observed=False
  for _ in range(120):
   async with engine.connect() as conn:observed=(await conn.execute(text("select wait_event_type from pg_stat_activity where pid=:pid"),{'pid':pids['second']})).scalar_one_or_none()=='Lock'
   if observed:break
   await asyncio.sleep(.025)
  release.set();await asyncio.wait_for(a,20);outcome=await asyncio.wait_for(b,20);assert observed
  async with factory() as db:
   n=await db.scalar(select(__import__('sqlalchemy').func.count()).select_from(ExemptExecutionEvent).where(ExemptExecutionEvent.version_id==c['version']));assert n==({'same_enable':1,'pause_before_context':2,'source_change':0,'period_lock':0}[scenario])
  print(json.dumps(dict(proof='EXEMPT_EXECUTION_LOCK_WAIT',scenario=scenario,wait_event_type='Lock',outcome=outcome,events=n)))
 finally:
  release.set()
  for task in [locals().get('a'),locals().get('b')]:
   if task and not task.done():task.cancel()
  async with factory() as db:
   if c.get('version'):await db.execute(delete(ExemptExecutionEvent).where(ExemptExecutionEvent.version_id==c['version']));await db.execute(delete(ExemptExecutionVersion).where(ExemptExecutionVersion.id==c['version']))
   if c.get('review'):await db.execute(delete(AttendanceExemptVersion).where(AttendanceExemptVersion.id==c['review']))
   if c.get('day'):await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id==c['day']));await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.id==c['day']))
   if c.get('plan'):await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id==c['plan']))
   if c.get('lock'):await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==c['lock']));await db.execute(delete(AttendanceLock).where(AttendanceLock.id==c['lock']))
   if c.get('employee'):await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==c['employee']))
   if c.get('shift'):await db.execute(delete(AttendanceShift).where(AttendanceShift.id==c['shift']))
   if c.get('source'):await db.execute(delete(AttendanceExempt).where(AttendanceExempt.id==c['source']))
   if c.get('employee'):await db.execute(delete(Employee).where(Employee.id==c['employee']))
   if c.get('dept'):await db.execute(delete(Department).where(Department.id==c['dept']))
   await db.commit()
  await engine.dispose()

@pytest.mark.asyncio
@pytest.mark.parametrize('method',['put','delete','catalog'])
async def test_outside_settings_scope_cannot_learn_execution_or_locked_period(execution,method):
 s=execution;source_id=s.full_source.id;await enabled(s)
 lock=AttendanceLock(name='不应泄露的锁定说明',employee_ids=[s.eid],start_date=D,end_date=D,created_by=s.actor,reason='范围核对');s.db.add(lock);await s.db.flush();s.db.add(AttendanceLockEvent(lock_id=lock.id,action='locked',actor_id=s.actor,reason='范围核对'));await s.db.commit()
 s.set_scope('dept_custom',[s.departments[1].id],own=False,permissions=frozenset({'attendance:write'}))
 if method=='catalog':r=await s.client.post('/api/v1/attendance/leave-types',json=dict(key='scoped_new',name='范围核对'))
 else:r=await getattr(s.client,method)(f'/api/v1/attendance/settings/exempts/{source_id}',**({'json':dict(target_type='employee',target_id=s.eid,reason='不能保存')} if method=='put' else {}))
 assert r.status_code==(409 if method=='catalog' else 404),r.text;assert '引用' not in r.text and '不应泄露' not in r.text
