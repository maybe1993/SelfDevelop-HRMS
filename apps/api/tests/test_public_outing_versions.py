"""公出核对版本：真实隔离库验证快照、权限、来源变化与锁等待。"""
from copy import deepcopy
from datetime import date
import asyncio,json,secrets
from types import SimpleNamespace
import pytest
from sqlalchemy import select,func,delete,text
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.core.config import get_settings
from app.models.attendance import OutingRule,AttendanceSpecial,AttendanceChange,DailyAttendance,PunchRecord,AttendanceMonthSummary
from app.models.approval import FlowInstance,PublicOutingApprovalEffect
from app.models.payroll import PayrollTask,PayrollDetail
from app.models.day_policy import AttendanceDayVersion,AttendanceDayEvent
from app.models.public_outing_version import PublicOutingRuleVersion
from app.models.system import Employee,Department
from app.services import public_outing_versions as service
from tests.test_hs01_scope import sample
BASE='/api/v1/attendance/public-outing-rule-versions'

async def source(s,**kw):
 s.set_scope('company',permissions=frozenset({'attendance:write'}))
 row=OutingRule(name='合成公出规则',kind='outing',scope_type='all',status='active',min_minutes=30,step_minutes=15,max_minutes=480,punch_required=True,count_rest_days=False)
 for k,v in kw.items():setattr(row,k,v)
 s.db.add(row);await s.db.commit();await s.db.refresh(row);return row

async def publish(s,row,**kw):
 body=dict(source_id=row.id,expected_digest=service.digest(service.snapshot(row)),employee_ids=[s.people[0].id],effective_from='2026-11-01',effective_to='2026-11-30');body.update(kw)
 return await s.client.post(BASE,json=body)

@pytest.mark.asyncio
async def test_frozen_parallel_drafts_replay_and_no_consumers(sample):
 s=sample;row=await source(s)
 models=[FlowInstance,PublicOutingApprovalEffect,AttendanceSpecial,AttendanceChange,DailyAttendance,PunchRecord,AttendanceMonthSummary,PayrollTask,PayrollDetail,AttendanceDayVersion,AttendanceDayEvent]
 before=[await s.db.scalar(select(func.count()).select_from(m)) for m in models]
 a=await publish(s,row);assert a.status_code==201,a.text;a=a.json();assert a['version']==1 and a['state']=='review_only' and a['consumer_state']=='review_only'
 replay=await publish(s,row);assert replay.status_code==201 and replay.json()['id']==a['id'] and replay.json()['idempotent'],replay.text
 original=deepcopy(a['snapshot']);row.name='修改后的原规则';row.kind='trip';row.min_minutes=90;await s.db.commit()
 b=await publish(s,row);assert b.status_code==201 and b.json()['version']==2 and b.json()['business_type']=='business_trip',b.text
 rows=(await s.client.get(BASE)).json();old=next(x for x in rows if x['id']==a['id']);assert old['snapshot']==original and old['state']=='needs_review' and old['snapshot_verified']
 assert len(rows)==2 and rows[0]['effective_from']==rows[1]['effective_from']
 for method in ('put','delete'):
  r=await getattr(s.client,method)(BASE+f"/{a['id']}");assert r.status_code in (404,405),r.text
 assert (await s.client.post(BASE+f"/{a['id']}/enable",json={})).status_code in (404,405)
 assert [await s.db.scalar(select(func.count()).select_from(m)) for m in models]==before

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[{'employee_ids':[]},{'employee_ids':[True]},{'employee_ids':[0]},{'employee_ids':[999999999]},{'effective_to':'2026-10-01'},{'expected_digest':'0'*64},{'unexpected':'bad'}])
async def test_bad_save_never_writes(sample,patch):
 s=sample;row=await source(s);r=await publish(s,row,**patch);assert r.status_code==422,r.text
 assert await s.db.scalar(select(func.count()).select_from(PublicOutingRuleVersion))==0

@pytest.mark.asyncio
async def test_duplicate_people_and_scope_boundary(sample):
 s=sample;row=await source(s,scope_type='department',scope_values=json.dumps([s.departments[0].id]))
 for ids in ([s.people[0].id]*2,[s.people[2].id],[s.people[3].id]):
  r=await publish(s,row,employee_ids=ids);assert r.status_code==422,r.text
 assert (await publish(s,row)).status_code==201
 s.people[0].department_id=s.departments[1].id;await s.db.commit()
 rows=(await s.client.get(BASE)).json();assert rows[0]['state']=='needs_review' and rows[0]['snapshot_verified']

@pytest.mark.asyncio
@pytest.mark.parametrize('kind,value',[('employee',None),('employee','[]'),('employee','broken'),('department','[true]'),('position','[999999999]'),('all','[1]')])
async def test_bad_original_scope_not_company_default(sample,kind,value):
 s=sample;row=await source(s,scope_type=kind,scope_values=value)
 assert (await publish(s,row)).status_code==422
 assert await s.db.scalar(select(func.count()).select_from(PublicOutingRuleVersion))==0

@pytest.mark.asyncio
async def test_stale_digest_stopped_source_and_missing_employee(sample):
 s=sample;row=await source(s);a=await s.client.get(BASE+f'/sources/{row.id}');assert a.status_code==200
 token=a.json()['digest'];row.name='保存前被修改';await s.db.commit()
 assert (await publish(s,row,expected_digest=token)).status_code==422
 first=await publish(s,row);assert first.status_code==201
 row.status='disabled';await s.db.commit();assert (await publish(s,row)).status_code==422
 rows=(await s.client.get(BASE)).json();assert rows[0]['state']=='needs_review' and rows[0]['snapshot_verified']
 row.status='active';s.people[0].status='disabled';await s.db.commit()
 assert (await publish(s,row)).status_code==422

@pytest.mark.asyncio
@pytest.mark.parametrize('scope,perms,expected',[('self',{'attendance:write'},404),('company',{'attendance:read'},403),('company',{'portal:access'},403)])
async def test_no_management_scope_leak(sample,scope,perms,expected):
 s=sample;row=await source(s);assert (await publish(s,row)).status_code==201;s.set_scope(scope,permissions=frozenset(perms))
 assert (await s.client.get(BASE)).status_code==expected
 assert (await s.client.get(BASE+f'/sources/{row.id}')).status_code==expected
 assert (await publish(s,row)).status_code==expected

@pytest.mark.asyncio
@pytest.mark.parametrize('field',['snapshot','employee_ids','effective_to'])
async def test_bad_snapshot_is_review_not_usable(sample,field):
 s=sample;row=await source(s);r=await publish(s,row);v=await s.db.get(PublicOutingRuleVersion,r.json()['id'])
 if field=='snapshot':v.snapshot=dict(v.snapshot,kind=['broken'])
 elif field=='employee_ids':v.employee_ids=[s.people[1].id]
 else:v.effective_to=date(2026,12,1)
 await s.db.commit();r=await s.client.get(BASE);assert r.status_code==200,r.text
 item=r.json()[0];assert item['state']=='needs_review' and not item['snapshot_verified'] and item['consumer_state']=='review_only'

@pytest.mark.asyncio
async def test_failure_after_flush_rolls_back_and_retry(sample,monkeypatch):
 from app.main import app
 from app.core.db import get_session
 s=sample;row=await source(s);original=service.save
 async def guarded():
  try:yield s.db
  except Exception:
   await s.db.rollback();raise
 app.dependency_overrides[get_session]=guarded
 async def broken(*args,**kw):
  await original(*args,**kw);raise ValueError('合成存储后失败')
 monkeypatch.setattr(service,'save',broken);r=await publish(s,row);assert r.status_code==422,r.text
 await s.db.refresh(row);await s.db.refresh(s.people[0])
 assert await s.db.scalar(select(func.count()).select_from(PublicOutingRuleVersion))==0
 monkeypatch.setattr(service,'save',original);assert (await publish(s,row)).status_code==201

@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['same','source_change'])
async def test_independent_transactions_observe_row_lock(scenario):
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);key='outing-version-'+secrets.token_hex(6)
 rid=eid=did=None;release=asyncio.Event();locked=asyncio.Event();started=asyncio.Event();pids={}
 try:
  async with factory() as db:
   d=Department(code=key,name='合成版本部门',status='active',level=1);db.add(d);await db.flush();did=d.id
   person=Employee(employee_no=key,name='合成版本员工',department_id=did,status='active');db.add(person);await db.flush();eid=person.id
   row=OutingRule(name=key,kind='outing',scope_type='all',status='active');db.add(row);await db.commit();await db.refresh(row);rid=row.id;token=service.digest(service.snapshot(row))
  async def first():
   async with factory() as db:
    async with db.begin():
     if scenario=='same':await service.save(db,rid,token,[eid],date(2026,11,1),date(2026,11,30),1)
     else:
      r=await db.scalar(select(OutingRule).where(OutingRule.id==rid).with_for_update());r.name=key+' changed';await db.flush()
     locked.set();await asyncio.wait_for(release.wait(),20)
  async def second():
   async with factory() as db:
    async with db.begin():
     pids['second']=await db.scalar(text('select pg_backend_pid()'));started.set()
     try:return await service.save(db,rid,token,[eid],date(2026,11,1),date(2026,11,30),2)
     except ValueError:return 'stale'
  a=asyncio.create_task(first());await asyncio.wait_for(locked.wait(),20);b=asyncio.create_task(second());await asyncio.wait_for(started.wait(),20)
  waited=False
  for _ in range(100):
   async with engine.connect() as c:waited=(await c.execute(text("select wait_event_type from pg_stat_activity where pid=:pid"),dict(pid=pids['second']))).scalar_one_or_none()=='Lock'
   if waited:break
   await asyncio.sleep(.03)
  release.set();await a;result=await b;assert waited,'未观察到真实数据库锁等待'
  async with factory() as db:n=await db.scalar(select(func.count()).select_from(PublicOutingRuleVersion).where(PublicOutingRuleVersion.source_id==rid))
  if scenario=='same':assert result[1] and n==1
  else:assert result=='stale' and n==0
  print(json.dumps(dict(proof='PUBLIC_OUTING_VERSION_LOCK_WAIT',scenario=scenario,wait_event_type='Lock',versions=n)))
 finally:
  release.set()
  for task in [locals().get('a'),locals().get('b')]:
   if task and not task.done():await task
  async with factory() as db:
   if rid:await db.execute(delete(PublicOutingRuleVersion).where(PublicOutingRuleVersion.source_id==rid));await db.execute(delete(OutingRule).where(OutingRule.id==rid))
   if eid:await db.execute(delete(Employee).where(Employee.id==eid))
   if did:await db.execute(delete(Department).where(Department.id==did))
   await db.commit()
  await engine.dispose()
