"""明确选一份核对版本，只读覆盖预览，不落入实际考勤。"""
from datetime import date
from dataclasses import replace
import pytest,pytest_asyncio
from sqlalchemy import select,func,delete
from app.models.attendance import OutingRule,DailyAttendance,PunchRecord,AttendanceChange,AttendanceMonthSummary,ShiftSchedule
from app.models.approval import FlowInstance,PublicOutingApprovalEffect
from app.models.public_outing_version import PublicOutingRuleVersion
from app.models.payroll import PayrollTask,PayrollDetail
from app.services import public_outing_versions as rules
from app.api.deps import get_current_principal
from app.main import app
from tests.test_public_outing_preview import preview_sample
from tests.test_public_outing_completion import public
from tests.test_approval_completion import completion
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample
BASE='/api/v1/attendance/public-outing-rule-versions'

@pytest_asyncio.fixture
async def version_preview(preview_sample):
 s=preview_sample;b=s.preview_body
 source=await s.db.get(OutingRule,b['source_id'])
 v,_=await rules.save(s.db,source.id,rules.digest(rules.snapshot(source)),[s.people[0].id],date(2026,11,1),date(2026,11,30),s.actor)
 await s.db.commit();await s.db.refresh(v)
 s.vbody=dict(rule_version_id=v.id,expected_rule_digest=v.digest,day_version_id=b['version_id'],expected_day_digest=b['expected_digest'],employee_ids=b['employee_ids'],start_date=b['start_date'],end_date=b['end_date'])
 async def run(**kw):return await s.client.post(BASE+'/preview',json=s.vbody|kw)
 s.vpreview=run;s.version=v;yield s

@pytest.mark.asyncio
async def test_selected_version_raw_coverage_leave_and_no_writes(version_preview):
 s=version_preview;await s.approved();await s.approved('leave',start_time='14:00',end_time='15:00',days='.125')
 models=[PublicOutingRuleVersion,FlowInstance,PublicOutingApprovalEffect,DailyAttendance,PunchRecord,AttendanceChange,AttendanceMonthSummary,PayrollTask,PayrollDetail]
 before=[await s.db.scalar(select(func.count()).select_from(m)) for m in models]
 r=await s.vpreview();assert r.status_code==200,r.text;r=r.json();assert r['items'][0]['total_minutes']==180
 assert r['rule_version']['id']==s.version.id and r['rule_version']['digest']==s.version.digest
 assert r['source_settings']['min_minutes']==300 and r['source_settings']['max_minutes']==60 and r['source_settings']['punch_required']
 assert r['preview_only'] and '未启用' in r['message']
 old=await s.preview();assert old.status_code==200 and old.json()['items']==r['items'] and 'rule_version' not in old.json()
 assert old.json()['input_digest']!=r['input_digest']
 assert [await s.db.scalar(select(func.count()).select_from(m)) for m in models]==before

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[{'rule_version_id':9999999},{'expected_rule_digest':'0'*64},{'day_version_id':9999999},{'expected_day_digest':'0'*64},{'employee_ids':[]},{'employee_ids':[True]},{'employee_ids':[99999999]},{'start_date':'2026-10-31'},{'end_date':'2026-12-01'},{'start_date':'2026-11-03'},{'source_id':1}])
async def test_bad_or_outside_request_wholly_refused(version_preview,patch):
 s=version_preview;r=await s.vpreview(**patch);assert r.status_code==422,r.text;assert 'items' not in r.json()

@pytest.mark.asyncio
async def test_duplicate_and_other_employee_never_clipped(version_preview):
 s=version_preview
 for ids in ([s.people[0].id]*2,[s.people[0].id,s.people[1].id]):assert (await s.vpreview(employee_ids=ids)).status_code==422

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['changed','disabled','trip','digest','employee'])
async def test_stale_or_broken_version_refused_without_fallback(version_preview,bad):
 s=version_preview;v=s.version;source=await s.db.get(OutingRule,v.source_id)
 if bad=='changed':source.min_minutes=90
 elif bad=='disabled':source.status='disabled'
 elif bad=='digest':v.digest='0'*64
 elif bad=='employee':s.people[0].status='disabled'
 else:
  source.kind='trip';v.snapshot=rules.snapshot(source);v.digest=rules.digest(rules.basis(v));s.vbody['expected_rule_digest']=v.digest
 await s.db.commit();r=await s.vpreview();assert r.status_code==422 and 'items' not in r.json(),r.text
 if bad=='changed':
  rows=(await s.client.get(BASE)).json();assert next(x for x in rows if x['id']==v.id)['snapshot']['min_minutes']==300
  assert (await s.preview()).status_code==200  # 原入口仍读当前原规则。

@pytest.mark.asyncio
async def test_explicit_overlapping_drafts_and_incomplete_data(version_preview):
 s=version_preview;await s.approved();source=await s.db.get(OutingRule,s.version.source_id)
 v,_=await rules.save(s.db,source.id,rules.digest(rules.snapshot(source)),[s.people[0].id],date(2026,11,2),date(2026,11,30),s.actor);await s.db.commit()
 a=await s.vpreview();b=await s.vpreview(rule_version_id=v.id,expected_rule_digest=v.digest)
 assert a.status_code==b.status_code==200 and a.json()['rule_version']['id']!=b.json()['rule_version']['id']
 assert a.json()['input_digest']!=b.json()['input_digest'] and a.json()['items']==b.json()['items']
 await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==date(2026,11,1)));await s.db.commit()
 r=await s.vpreview();assert r.status_code==200 and r.json()['items'][0]['total_minutes'] is None

@pytest.mark.asyncio
async def test_employee_has_no_version_preview_access(version_preview):
 s=version_preview;p=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(p,is_super=False,permission_codes=frozenset({'portal:access'}),scopes=(('self',frozenset()),))
 assert (await s.vpreview()).status_code==403

@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['source_change','same_save'])
@pytest.mark.parametrize('business_type',['outing','business_trip'])
@pytest.mark.parametrize('trial',[False,True])
async def test_preview_waits_for_real_source_transaction(scenario,business_type,trial,monkeypatch):
 import asyncio,secrets,json
 from sqlalchemy import text
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.core.config import get_settings
 from app.models.system import Department,Employee
 from app.api import public_outing_versions as route
 from app.api.auth import ApiError
 from app.services import public_outing_preview as coverage
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);key='version-preview-'+secrets.token_hex(6)
 rid=eid=did=None;release=asyncio.Event();locked=asyncio.Event();started=asyncio.Event();pids={}
 async def manager(*args):pass
 async def checked_coverage(*args,review,**kwargs):return dict(selected=review.id,snapshot=review.snapshot,source_settings=review.snapshot,items=[],input_digest='a'*64)
 monkeypatch.setattr(route,'require_manager',manager);monkeypatch.setattr(coverage,'evaluate',checked_coverage)
 try:
  async with factory() as db:
   d=Department(code=key,name='合成版本预览部门',status='active',level=1);db.add(d);await db.flush();did=d.id
   person=Employee(employee_no=key,name='合成版本预览员工',department_id=did,status='active');db.add(person);await db.flush();eid=person.id
   source=OutingRule(name=key,kind='trip' if business_type=='business_trip' else 'outing',scope_type='all',status='active',min_minutes=30);db.add(source);await db.flush();rid=source.id
   token=rules.digest(rules.snapshot(source));v,_=await rules.save(db,rid,token,[eid],date(2026,11,1),date(2026,11,30),1);await db.commit();vid=v.id;vdigest=v.digest
  payload=(route.MinuteTrialIn if trial else route.PreviewIn)(**({'business_type':business_type} if trial else {}),rule_version_id=vid,expected_rule_digest=vdigest,day_version_id=1,expected_day_digest='a'*64,employee_ids=[eid],start_date=date(2026,11,2),end_date=date(2026,11,2))
  async def first():
   async with factory() as db:
    async with db.begin():
     if scenario=='same_save':await rules.save(db,rid,token,[eid],date(2026,11,1),date(2026,11,30),2)
     else:
      r=await db.scalar(select(OutingRule).where(OutingRule.id==rid).with_for_update());r.min_minutes=90;await db.flush()
     locked.set();await asyncio.wait_for(release.wait(),20)
  async def second():
   async with factory() as db:
    async with db.begin():
     pids['second']=await db.scalar(text('select pg_backend_pid()'));started.set()
     try:return await (route.minute_trial if trial else route.trip_preview if business_type=='business_trip' else route.preview)(payload,db,None)
     except ApiError:return 'stale'
  a=asyncio.create_task(first());await asyncio.wait_for(locked.wait(),20);b=asyncio.create_task(second());await asyncio.wait_for(started.wait(),20)
  waited=False
  for _ in range(100):
   async with engine.connect() as c:waited=(await c.execute(text('select wait_event_type from pg_stat_activity where pid=:pid'),dict(pid=pids['second']))).scalar_one_or_none()=='Lock'
   if waited:break
   await asyncio.sleep(.03)
  release.set();await a;result=await b;assert waited,'未观察到真实数据库锁等待'
  if scenario=='source_change':assert result=='stale'
  else:assert result['selected']==vid and result['snapshot']['min_minutes']==30
  async with factory() as db:
   rows=(await db.scalars(select(PublicOutingRuleVersion).where(PublicOutingRuleVersion.source_id==rid))).all();assert len(rows)==1 and rows[0].snapshot['min_minutes']==30
  print(json.dumps(dict(proof='PUBLIC_OUTING_VERSION_PREVIEW_LOCK_WAIT',scenario=scenario,consumer=business_type,trial=trial,wait_event_type='Lock',version_unchanged=True,coverage_stub='only tests admission lock; coverage verified separately')))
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
