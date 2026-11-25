"""豁免全勤候选与明确参数；只有独立隔离库，不接实际日报。"""
from datetime import date
from types import SimpleNamespace as N
import json,pytest,pytest_asyncio
from sqlalchemy import select,delete
from app.models.attendance import AttendanceExempt,LeaveType,LeaveRecord,LeaveUsage,LeaveQuota,DailyAttendance,PunchRecord,AttendanceChange,ShiftSchedule,AttendanceShift
from app.models.exempt_version import AttendanceExemptVersion
from app.models.approval import FlowInstance,FlowActionLog,FlowNodeInstance
from app.models.payroll import PayrollTask,PayrollDetail
from app.services.attendance_rules import Shift,ShiftSegment
from app.services.attendance_calc import PunchRow
from app.services.exempt_full_preview import candidate
from app.services import exempt_versions as service
from app.services.day_policy_rules import DEFAULTS
from tests.test_public_outing_preview import preview_sample
from tests.test_public_outing_completion import public
from tests.test_approval_completion import completion
from tests.test_request_contract import requests_sample
from tests.test_exempt_versions import source,publish
from tests.test_hs01_scope import sample

BASE='/api/v1/attendance/exempt-review-versions'
D=date(2026,11,2)
WORK=Shift(code='test',name='白班',segments=(ShiftSegment(540,720,'work'),ShiftSegment(720,780,'rest'),ShiftSegment(780,1080,'work')))
def leave(a=840,b=960,key='personal',start=D,end=D):return N(start_date=start,end_date=end,start_minute=a,end_minute=b,leave_type=key)
def policy(punch=True,keys=('personal',)):return dict(punch_exempt=punch,leave_type_keys=list(keys))
def cards(a=540,b=1080):return [PunchRow(D,'punch_in',a),PunchRow(D,'punch_out',b)]

@pytest.mark.parametrize('p,records,punches,expected,credit,deduct',[
 (policy(),[],[],480,0,0),(policy(),[leave()],[],480,120,0),
 (policy(keys=()),[leave()],[],360,0,120),
 (policy(False),[leave()],[],120,120,0),
 (policy(False,()),[leave()],cards(),360,0,120),
 (policy(False),[],cards(600,1020),360,0,0),
 (policy(),[leave(840,960),leave(900,1020)],[],480,180,0),
 (policy(keys=()),[leave(840,960),leave(900,1020)],[],300,0,180),
])
def test_candidate_work_break_flags_and_unions(p,records,punches,expected,credit,deduct):
 r=candidate(D,WORK,punches,records,p);assert r['scheduled_minutes']==480 and r['candidate_minutes']==expected and r['exempt_leave_minutes']==credit and r['deducted_leave_minutes']==deduct
 assert r['full_attendance_candidate']==(expected==480)

def test_conflicting_leave_categories_need_review():
 with pytest.raises(ValueError,match='重叠'):candidate(D,WORK,[],[leave(),leave(900,1020,'annual')],policy())

def test_rest_is_not_full_attendance_and_night_leave_is_continuous():
 r=candidate(D,Shift(code='r',name='休息',segments=(),day_type='rest'),[],[],policy());assert r['candidate_minutes']==0 and r['rest_day'] and not r['full_attendance_candidate']
 night=Shift(code='n',name='夜班',segments=(ShiftSegment(1320,1560,'work'),ShiftSegment(1560,1620,'rest'),ShiftSegment(1620,1860,'work')))
 r=candidate(D,night,[],[leave(180,240,start=date(2026,11,3),end=date(2026,11,3))],policy(keys=()));assert r['candidate_minutes']==420 and r['deducted_leave_minutes']==60

async def save_policy(s,row,punch=True,keys=None,**extra):
 src=(await s.client.get(BASE+f'/sources/{row.id}')).json();data=dict(punch_exempt=punch,leave_type_keys=[v['key'] for v in src['catalog']] if keys is None else keys,expected_catalog_digest=src['catalog_digest']);data.update(extra)
 return await publish(s,row,policy=data)

@pytest.mark.asyncio
async def test_old_digest_stays_identical_new_flags_frozen_and_replay(sample):
 s=sample;row=await source(s);old=await publish(s,row);assert old.status_code==201
 original=old.json();assert original['attendance_policy'] is None
 a=await save_policy(s,row);assert a.status_code==201,a.text;data=a.json();assert data['attendance_policy']['punch_exempt'] and data['attendance_policy']['leave_type_keys']
 assert (await save_policy(s,row)).json()['id']==data['id']
 b=await save_policy(s,row,False,[]);assert b.status_code==201 and b.json()['attendance_policy']['leave_type_keys']==[]
 oldrow=await s.db.get(AttendanceExemptVersion,original['id']);service.verify(oldrow);assert oldrow.digest==original['digest'] and 'attendance_policy' not in service.basis(oldrow)
 lt=await s.db.scalar(select(LeaveType).where(LeaveType.status=='active'));lt.name+='改名';await s.db.commit()
 rows=(await s.client.get(BASE)).json();assert next(v for v in rows if v['id']==data['id'])['state']=='needs_review';assert next(v for v in rows if v['id']==data['id'])['attendance_policy']==data['attendance_policy']

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[{'punch_exempt':1},{'leave_type_keys':['unknown']},{'leave_type_keys':['personal','personal']},{'expected_catalog_digest':'0'*64}])
async def test_invalid_policy_never_saves(sample,patch):
 s=sample;row=await source(s);r=await save_policy(s,row,**patch);assert r.status_code==422,r.text
 assert not (await s.db.scalars(select(AttendanceExemptVersion))).all()

@pytest_asyncio.fixture
async def full(preview_sample):
 s=preview_sample;row=AttendanceExempt(target_type='employee',target_id=s.people[0].id,reason='全勤测试',no_punch_display=False);s.db.add(row);await s.db.commit()
 src=(await s.client.get(BASE+f'/sources/{row.id}')).json()
 body=dict(source_id=row.id,expected_digest=src['digest'],employee_ids=[s.people[0].id],effective_from='2026-11-01',effective_to='2026-11-30',policy=dict(punch_exempt=True,leave_type_keys=[x['key'] for x in src['catalog']],expected_catalog_digest=src['catalog_digest']))
 r=await s.client.post(BASE,json=body);assert r.status_code==201,r.text;s.full_version=r.json();s.full_source=row;s.full_save=body
 p=await s.client.post('/api/v1/attendance/settings/day-policies',json=dict(DEFAULTS,name='全勤排班日',scenario='exempt',method='schedule_day',scope_type='employee',scope_values=[s.people[0].id],effective_from='2026-11-01',effective_to='2026-11-30'));assert p.status_code==201,p.text
 plan=p.json();s.full_body=dict(version_id=s.full_version['id'],expected_digest=s.full_version['digest'],day_version_id=plan['id'],expected_day_digest=plan['digest'],employee_ids=[s.people[0].id],start_date='2026-11-02',end_date='2026-11-02')
 async def run(**kw):return await s.client.post(BASE+'/full-preview',json=s.full_body|kw)
 s.full_preview=run;yield s

async def business(s):
 out=[]
 for m in [LeaveRecord,LeaveUsage,LeaveQuota,DailyAttendance,PunchRecord,AttendanceChange,FlowInstance,FlowNodeInstance,FlowActionLog,PayrollTask,PayrollDetail]:
  rows=(await s.db.scalars(select(m).order_by(*m.__table__.primary_key.columns).execution_options(populate_existing=True))).all();out.append(json.dumps([{c.name:getattr(r,c.name) for c in m.__table__.columns} for r in rows],default=str,sort_keys=True))
 return out

@pytest.mark.asyncio
async def test_real_approved_leave_full_and_unselected_deduction_no_writes(full):
 s=full;await s.approved('leave',start_time='14:00',end_time='15:00',days='0.125')
 before=await business(s);a=await s.full_preview();assert a.status_code==200,a.text;a=a.json();assert a['complete'] and a['rows'][0]['candidate_minutes']==480 and a['rows'][0]['exempt_leave_minutes']==60
 assert (await s.full_preview()).json()['basis_digest']==a['basis_digest'];assert await business(s)==before
 body=dict(s.full_save);body['policy']=dict(body['policy'],leave_type_keys=[]);r=await s.client.post(BASE,json=body);assert r.status_code==201
 b=await s.full_preview(version_id=r.json()['id'],expected_digest=r.json()['digest']);assert b.json()['rows'][0]['candidate_minutes']==420 and b.json()['rows'][0]['deducted_leave_minutes']==60
 assert await business(s)==before

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['source','catalog','missing_schedule','untrusted_leave','wrong_day','outside','legacy','night_missing_neighbor'])
async def test_full_preview_rejects_or_marks_unknown(full,bad):
 s=full;kw={};reject=bad in ('source','catalog','wrong_day','outside','legacy')
 if bad=='source':s.full_source.reason='已变化'
 elif bad=='catalog':
  t=await s.db.scalar(select(LeaveType).where(LeaveType.status=='active'));t.name+='变化'
 elif bad in ('missing_schedule','night_missing_neighbor'):
  day=D if bad=='missing_schedule' else date(2026,11,1)
  await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==day))
  if bad=='night_missing_neighbor':
   schedule=await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==D));shift=await s.db.get(AttendanceShift,schedule.shift_id);shift.start_minute=1320;shift.end_minute=420;shift.end_day_offset=1;shift.break_start_minute=120;shift.break_end_minute=180
 elif bad=='untrusted_leave':s.db.add(LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=D,end_date=D,start_minute=840,end_minute=900,status='approved'))
 elif bad=='wrong_day':kw.update(day_version_id=s.preview_body['version_id'],expected_day_digest=s.preview_body['expected_digest'])
 elif bad=='outside':kw['employee_ids']=[s.people[1].id]
 elif bad=='legacy':
  b=dict(s.full_save);b.pop('policy');r=await s.client.post(BASE,json=b);kw.update(version_id=r.json()['id'],expected_digest=r.json()['digest'])
 await s.db.commit();before=await business(s);r=await s.full_preview(**kw)
 if reject:assert r.status_code==422,r.text
 else:assert r.status_code==200 and not r.json()['complete'] and r.json()['rows'][0]['candidate_minutes'] is None,r.text
 assert await business(s)==before

@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['update','insert'])
async def test_catalog_snapshot_blocks_real_concurrent_change(operation):
 import asyncio,secrets
 from sqlalchemy import text,func
 from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
 from app.core.config import get_settings
 from app.models.system import Employee,Department
 url=get_settings().DATABASE_URL;assert '/isolated' in url or '/hs01_' in url
 engine=create_async_engine(url);factory=async_sessionmaker(engine,expire_on_commit=False);key='ef-'+secrets.token_hex(6)
 release=asyncio.Event();locked=asyncio.Event();started=asyncio.Event();pids={};rid=eid=did=tid=None
 try:
  async with factory() as db:
   d=Department(code=key,name='隔离全勤部门',status='active',level=1);db.add(d);await db.flush();did=d.id
   e=Employee(employee_no=key,name='隔离全勤员工',department_id=did,status='active');db.add(e);await db.flush();eid=e.id
   row=AttendanceExempt(target_type='employee',target_id=eid,reason=key,no_punch_display=False);db.add(row)
   t=LeaveType(key=key,name='合成假别',status='active',min_unit='hour');db.add(t);await db.commit();rid=row.id;tid=t.id;token=service.digest(service.snapshot(row));cat=await service.catalog(db);pol=dict(punch_exempt=True,leave_type_keys=[x['key'] for x in cat],expected_catalog_digest=service.digest(cat))
  async def first():
   async with factory() as db:
    async with db.begin():
     result=await service.save(db,rid,token,[eid],date(2026,11,1),date(2026,11,30),1,pol)
     locked.set();await asyncio.wait_for(release.wait(),20);return result[0].id
  async def second():
   async with factory() as db:
    async with db.begin():
     pids['second']=await db.scalar(text('select pg_backend_pid()'));started.set()
     if operation=='update':await db.execute(text("update leave_type set name='目录已变化' where id=:id"),{'id':tid})
     else:db.add(LeaveType(key=key+'-new',name='新合成假别',status='active',min_unit='hour'));await db.flush()
  a=asyncio.create_task(first());await asyncio.wait_for(locked.wait(),20);b=asyncio.create_task(second());await asyncio.wait_for(started.wait(),20)
  waited=False
  for _ in range(100):
   async with engine.connect() as c:waited=(await c.execute(text('select wait_event_type from pg_stat_activity where pid=:pid'),{'pid':pids['second']})).scalar_one_or_none()=='Lock'
   if waited:break
   await asyncio.sleep(.03)
  release.set();vid=await a;await b;assert waited,'未观察到假别目录真实锁等待'
  async with factory() as db:
   v=await db.get(AttendanceExemptVersion,vid);service.verify(v);assert (await service.state(db,v))[0]=='needs_review'
  print(json.dumps(dict(proof='EXEMPT_CATALOG_LOCK_WAIT',operation=operation,wait_event_type='Lock')))
 finally:
  release.set()
  for task in [locals().get('a'),locals().get('b')]:
   if task and not task.done():await task
  async with factory() as db:
   if rid:await db.execute(delete(AttendanceExemptVersion).where(AttendanceExemptVersion.source_id==rid));await db.execute(delete(AttendanceExempt).where(AttendanceExempt.id==rid))
   if eid:await db.execute(delete(Employee).where(Employee.id==eid))
   if did:await db.execute(delete(Department).where(Department.id==did))
   await db.execute(delete(LeaveType).where(LeaveType.key.in_([key,key+'-new'])));await db.commit()
  await engine.dispose()
