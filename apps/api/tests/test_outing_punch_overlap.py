"""明确已启用方案的重叠核对：真实日报、原选卡及只读事务。"""
from datetime import date
from dataclasses import replace
from copy import deepcopy
import json
import pytest,pytest_asyncio
from sqlalchemy import select,delete
from app.main import app
from app.api.deps import get_current_principal
from app.models.attendance import PunchRecord,DailyAttendance,AttendanceShift,AttendanceImportBatch,OutingRule,ShiftSchedule
from app.models.outing_execution import OutingExecutionVersion,OutingExecutionEvent
from app.models.attendance_lock import AttendanceLock,AttendanceLockEvent
from tests.test_outing_execution import (execution,created,acted,daily,minute_sample,version_preview,
    preview_sample,public,completion,requests_sample,sample)
from tests.test_business_trip_preview import data
from tests.outing_rule_write_client import accounts, hr_rule_client  # noqa: F401
BASE='/api/v1/attendance/outing-execution/punch-overlap-preview'
DAY=date(2026,11,2)

@pytest_asyncio.fixture
async def overlap_sample(execution):
 s=execution
 s.cards=[PunchRecord(employee_id=s.eid,work_date=DAY,punch_type=k,punch_minute=m,
              source_system='overlap-synthetic',external_id=s.prefix+k,content_hash='a'*64)
          for k,m in [('punch_in',540),('punch_out',900)]]
 s.db.add_all(s.cards);await s.db.commit()
 async def start(leave=False,outing=True,**kw):
  if outing:await s.approved(**kw)
  if leave:await s.approved('leave',start_time='14:00',end_time='15:00',days='.125')
  s.orow=await acted(s,await created(s));assert (await s.erecalc()).status_code==200
  s.obody=dict(version_id=s.orow['id'],expected_digest=s.orow['digest'],expected_event_id=s.orow['last_event_id'],employee_ids=[s.eid],start_date=str(DAY),end_date=str(DAY))
 async def preview(**kw):return await s.client.post(BASE,json=s.obody|kw)
 s.ostart=start;s.opreview=preview;yield s

async def snapshot(db):
 extra={}
 for model in (OutingExecutionVersion,OutingExecutionEvent,AttendanceLock,AttendanceLockEvent):
  extra[model.__tablename__]=[dict(x) for x in (await db.execute(select(model.__table__).order_by(model.id))).mappings()]
 return await data(db),json.dumps(extra,sort_keys=True,default=str)

def good(r):assert r.status_code==200,r.text;return r.json()
def first(r):return good(r)['items'][0]['days'][0]

@pytest.mark.asyncio
async def test_real_daily_full_overlap_leave_and_no_business_writes(overlap_sample):
 s=overlap_sample;await s.ostart(leave=True);before=await snapshot(s.db)
 r=good(await s.opreview());d=r['items'][0]['days'][0]
 assert [d[k] for k in ('actual_minutes','punch_work_minutes','outing_coverage_minutes','overlap_minutes','outing_non_overlap_minutes','outing_minutes')]==[300,300,180,180,0,90]
 assert d['original_exceptions']['early_leave_minutes']==180 and d['intervals']['outing']==[[600,720],[780,840]]
 assert r['totals']['overlap_minutes']==180 and r['preview_only'] and r['algorithm']=='outing-punch-overlap-preview-v1'
 assert good(await s.opreview())['input_digest']==r['input_digest'] and await snapshot(s.db)==before
 assert (await s.client.get('/api/v1/my/attendance/summary?period=2026-11')).json()['days'][0]['actual_minutes']==300

@pytest.mark.asyncio
@pytest.mark.parametrize('pin,pout,start,end,expected',[
 (540,720,'13:00','16:00',[180,180,180,0,180,90]),
 (480,1140,'13:00','16:00',[600,480,180,180,0,90]),
 (540,840,'10:00','16:00',[240,240,300,180,120,90]),
 (540,900,'15:00','16:00',[300,300,60,0,60,60]),
])
async def test_partial_empty_overlap_and_outside_work_are_distinct(overlap_sample,pin,pout,start,end,expected):
 s=overlap_sample;s.cards[0].punch_minute=pin;s.cards[1].punch_minute=pout;await s.db.commit();await s.ostart(start_time=start,end_time=end)
 d=first(await s.opreview());assert [d[k] for k in ('actual_minutes','punch_work_minutes','outing_coverage_minutes','overlap_minutes','outing_non_overlap_minutes','outing_minutes')]==expected

@pytest.mark.asyncio
async def test_no_outing_is_reliable_zero_with_complete_cards(overlap_sample):
 s=overlap_sample;await s.ostart(outing=False);r=good(await s.opreview());assert r['totals']['outing_minutes']==0 and r['totals']['outing_coverage_minutes']==0 and r['items'][0]['days'][0]['status']=='ready'

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['missing_daily','one_card','both_cards','stale_card','actual','selection','basis','receipt'])
async def test_unknown_never_zero_or_complete_total(overlap_sample,bad):
 s=overlap_sample;await s.ostart();d=await daily(s)
 if bad=='missing_daily':await s.db.delete(d)
 elif bad in ('one_card','both_cards'):
  await s.db.delete(s.cards[1])
  if bad=='both_cards':await s.db.delete(s.cards[0])
 elif bad=='stale_card':s.cards[1].punch_minute+=1
 elif bad=='actual':d.actual_minutes+=1
 elif bad=='selection':d.punch_selection_basis={'broken':True}
 elif bad=='basis':d.outing_basis={}
 else:
  from app.models.approval import PublicOutingApprovalEffect
  receipt=await s.db.scalar(select(PublicOutingApprovalEffect));receipt.payload_hash='0'*64
 await s.db.commit()
 if bad in ('one_card','both_cards'):assert (await s.erecalc()).status_code==200
 before=await snapshot(s.db);r=good(await s.opreview());day=r['items'][0]['days'][0]
 assert day['status']=='needs_review' and day['issues'] and all(day[k] is None for k in ('actual_minutes','outing_minutes','overlap_minutes'))
 assert r['totals'] is None and r['items'][0]['totals'] is None and await snapshot(s.db)==before

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[dict(version_id=99999),dict(expected_digest='0'*64),dict(expected_event_id=99999),dict(employee_ids=[]),dict(employee_ids=[True]),dict(start_date='2026-11-01'),dict(end_date='2026-11-03'),dict(start_date='2026-11-03',end_date='2026-11-02'),dict(source_id=1)])
async def test_scope_or_identity_must_not_expand(overlap_sample,patch):
 s=overlap_sample;await s.ostart();before=await snapshot(s.db);r=await s.opreview(**patch);assert r.status_code==422 and 'items' not in r.json();assert await snapshot(s.db)==before

@pytest.mark.asyncio
async def test_other_employee_and_duplicate_scope_rejected(overlap_sample):
 s=overlap_sample;await s.ostart();assert (await s.opreview(employee_ids=[s.people[1].id])).status_code==422
 assert (await s.opreview(employee_ids=[s.eid,s.eid])).status_code==422

@pytest.mark.asyncio
@pytest.mark.parametrize('change',['stop','replace','source','day_stop'])
async def test_source_or_version_change_refuses_old_preview(overlap_sample,change):
 s=overlap_sample;await s.ostart();old=good(await s.opreview())['input_digest']
 if change=='stop':await acted(s,s.orow,'stopped')
 elif change=='replace':await acted(s,await created(s,name='新接替',replaces_id=s.orow['id']))
 elif change=='source':s.minute_source.step_minutes=30;await s.db.commit()
 else:
  p=s.eplan;r=await s.client.post(f"/api/v1/attendance/settings/day-policies/{p['id']}/stopped",json=dict(expected_digest=p['digest'],expected_event_id=p['event_id']));assert r.status_code==200
 before=await snapshot(s.db);r=await s.opreview();assert r.status_code==422 and old not in r.text and await snapshot(s.db)==before

@pytest.mark.asyncio
async def test_locked_period_allows_read_only_and_employee_is_forbidden(overlap_sample):
 s=overlap_sample;await s.ostart();r=await s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='只读重叠锁定',employee_ids=[s.eid],start_date=str(DAY),end_date=str(DAY),reason='验证锁定期间只读'));assert r.status_code==201,r.text
 before=await snapshot(s.db);assert first(await s.opreview())['status']=='ready' and await snapshot(s.db)==before
 p=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(p,is_super=False,permission_codes=frozenset({'portal:access','attendance:read'}),scopes=(('self',frozenset()),))
 assert (await s.opreview()).status_code==403

@pytest.mark.asyncio
async def test_conflicting_sources_reuse_regular_selection_and_stored_basis(overlap_sample):
 s=overlap_sample;batch=AttendanceImportBatch(batch_no=s.prefix+'device',source_system='device',authenticated_device=True);s.db.add(batch);await s.db.flush()
 s.cards[1].source_system='makeup_approval';s.cards[1].punch_minute=1070
 device=PunchRecord(employee_id=s.eid,work_date=DAY,punch_type='punch_out',punch_minute=1085,source_system='device',import_batch_id=batch.id,external_id=s.prefix+'device-out',content_hash='b'*64);s.db.add(device);await s.db.commit()
 await s.ostart();d=first(await s.opreview());assert d['actual_minutes']==485 and d['punch_work_minutes']==480
 assert any(c['id']==device.id for c in d['selected_cards']) and not any(c['id']==s.cards[1].id for c in d['selected_cards'])
 assert d['selection_basis']==(await daily(s)).punch_selection_basis

@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['preview_first','stop_first','rule_write'])
async def test_real_overlap_transaction_wait(scenario,hr_rule_client):
 import asyncio,secrets,json
 from sqlalchemy import text
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.core.config import get_settings
 from app.models.system import Department,Employee
 from app.models.attendance import AttendanceShift
 from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
 from app.services import day_policy_rules
 from app.services import public_outing_versions as reviews,outing_execution as service
 from app.services.attendance_freshness import lock_sources
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);prefix='overlap-lock-'+secrets.token_hex(5)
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
   row,_=await service.save(db,name='第一个方案',**params);other,_=await service.save(db,name='冲突方案',**params);cleanup['versions']=[row.id,other.id];a=(row.id,row.digest);b=(other.id,other.digest);_,enabled,_=await service.action(db,version_id=a[0],checksum=a[1],expected_event_id=0,action='enabled',reason='先启用',actor=1);enabled_id=enabled.id;await db.commit()
  from app.services.outing_punch_overlap import preview as overlap_preview
  body=dict(version_id=a[0],expected_digest=a[1],expected_event_id=enabled_id,employee_ids=[cleanup['emp']],start_date=date(2026,11,2),end_date=date(2026,11,2))
  if scenario=='rule_write':rule_client,rule_path=await hr_rule_client(cleanup['source'],pids,second_started)
  async def first():
   async with factory() as db:
    if scenario in ('preview_first','rule_write'):assert (await overlap_preview(db,**body))['totals'] is None
    else:await service.action(db,version_id=a[0],checksum=a[1],expected_event_id=enabled_id,action='stopped',reason='并发暂停',actor=1)
    ready.set();await release.wait();await db.commit()
  async def second():
   if scenario=='rule_write':
    payload=dict(name=prefix,kind='outing',scope_type='employee',scope_values=[cleanup['emp']],min_minutes=None,step_minutes=None,max_minutes=60,punch_required=False,count_rest_days=False)
    response=await rule_client.put(rule_path,json=payload);assert response.status_code==200,response.text
   else:
    async with factory() as db:
     pids['second']=await db.scalar(text('select pg_backend_pid()'));second_started.set()
     if scenario=='preview_first':await service.action(db,version_id=a[0],checksum=a[1],expected_event_id=enabled_id,action='stopped',reason='后行暂停',actor=1)
     else:
      with pytest.raises(ValueError,match='已暂停|启停记录'):await overlap_preview(db,**body)
     await db.commit()
  task1=asyncio.create_task(first());await asyncio.wait_for(ready.wait(),10);task2=asyncio.create_task(second());await asyncio.wait_for(second_started.wait(),10)
  observed=False
  async with factory() as db:
   for _ in range(200):
    if await db.scalar(text("select count(*) from pg_stat_activity where pid=:pid and wait_event_type='Lock'"),{'pid':pids['second']}):observed=True;break
    await asyncio.sleep(.025)
  assert observed and not task2.done();release.set();await asyncio.wait_for(asyncio.gather(task1,task2),15)
  async with factory() as db:
   rows,events,latest=await service.load(db);own=[e for e in events if e.version_id in cleanup['versions']];assert [e.action for e in own]==(['enabled'] if scenario=='rule_write' else ['enabled','stopped'])
   if scenario=='rule_write':assert (await db.get(OutingRule,cleanup['source'])).max_minutes==60
  print(json.dumps(dict(proof='OUTING_OVERLAP_LOCK_WAIT',scenario=scenario,wait_event_type='Lock',events=len(own))))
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

