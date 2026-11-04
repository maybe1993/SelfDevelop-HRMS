"""统一跨天归属：场景、范围、版本切换、明确启用及跨日消费者。"""
from datetime import date,timedelta
from types import SimpleNamespace as N
from decimal import Decimal
import pytest
from sqlalchemy import select
from app.services import day_policy_rules as rules
from app.services.rule_versions import digest
from app.models.day_policy import AttendanceDayVersion,AttendanceDayEvent
from app.models.attendance import PunchRecord,AttendanceShift,ShiftSchedule,DailyAttendance
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from tests.test_attendance_freshness import basis
from tests.test_overtime_intervals import approved
from tests.test_overtime_execution import day
from tests.test_request_contract import concurrent_requests
from tests.test_hs02_sessions import accounts
BASE='/api/v1/attendance/settings/day-policies'
D=date(2026,10,20)

def value(**kw):return dict(rules.DEFAULTS,name='合成归属方案',scenario='overtime_approval',method='start_day',scope_type='employee',scope_values=[7],**kw)
def row(i=1,plan=1,version=1,start=D,end=D+timedelta(days=10),**kw):
 v=value();v.update(kw);return N(id=i,plan_id=plan,version=version,effective_from=start,effective_to=end,snapshot=v,digest=digest(v))
def event(i=1,vid=1,kind='enabled'):return N(id=i,version_id=vid,action=kind)
def body(s,**kw):
 v=value();v.update(scope_values=[s.people[0].id] if hasattr(s,'people') else [s.eid]);v.update(kw)
 return dict(v,effective_from='2026-10-20',effective_to='2026-10-21')
async def enable(s,v,kind='enabled'):
 return await s.client.post(f"{BASE}/{v['id']}/{kind}",json={'expected_digest':v['digest'],'expected_event_id':v['event_id']})


def test_scenes_and_axes_are_independent():
 assert len(rules.catalog())==13
 assert rules.SCENES['leave_quota'][1]!=rules.SCENES['leave_attendance'][1]
 for scene,(_,methods,_) in rules.SCENES.items():
  v=value();v.update(scenario=scene,method=methods[0]);rules.validate(v)
  if scene not in rules.SUPPORTED:
   with pytest.raises(ValueError):rules.supported(v)

@pytest.mark.parametrize('patch',[{'scope_values':[]},{'scope_values':[True]},{'scope_values':[7,7]},{'scope_type':'company','scope_values':[7]},{'conflict_action':'ignore'},{'timezone':'invalid/zone'}])
def test_bad_ranges_and_unsafe_defaults_rejected(patch):
 v=value();v.update(patch)
 with pytest.raises(ValueError):rules.validate(v)

def test_priority_conflicts_and_no_old_version_revival():
 a=row(scope_type='company',scope_values=[]);b=row(2,2,scope_type='department',scope_values=[3]);c=row(3,3)
 emp=N(id=7,department_id=3,position_id=4)
 active=rules.windows([a,b,c],[event(),event(2,2),event(3,3)])
 assert rules.choose(active,emp,D)[0].id==3
 with pytest.raises(ValueError):rules.choose(active+[(row(4,4),event(4,4),D,D)],emp,D)
 old=row();new=row(2,1,2,start=D+timedelta(days=2),end=D+timedelta(days=3))
 windows=rules.windows([old,new],[event(),event(2,2,'stopped')])
 assert rules.choose(windows,emp,D)[0].id==1
 assert rules.choose(windows,emp,D+timedelta(days=2))[1].action=='stopped'
 assert rules.choose(windows,emp,D+timedelta(days=4)) is None

@pytest.mark.asyncio
async def test_catalog_self_only_no_management_and_strict_ids(sample):
 s=sample;s.set_scope('self',permissions=frozenset({'portal:access'}))
 r=await s.client.get(BASE+'/catalog');assert r.status_code==200 and not r.json()['can_manage']
 assert (await s.client.get(BASE)).status_code==403
 assert (await s.client.post(BASE,json=body(s))).status_code==403
 s.set_scope('company',permissions=frozenset({'attendance:write'}))
 r=await s.client.post(BASE,json=body(s,scope_values=[True]));assert r.status_code==422
 r=await s.client.post(BASE,json=body(s,scope_values=[]));assert r.status_code==404
 r=await s.client.post(BASE,json=body(s,scope_values=[999999]));assert r.status_code==404
 r=await s.client.post(BASE,json=dict(body(s),plan_id=True));assert r.status_code==422
 r=await s.client.post(BASE+'/preview',json={'employee_id':s.people[0].id,'work_date':'2026-10-20','scenario':'invalid'});assert r.status_code==404
 assert not (await s.db.execute(select(AttendanceDayVersion))).scalars().all()

@pytest.mark.asyncio
async def test_draft_support_dates_and_conflict(sample):
 s=sample;s.set_scope('company',permissions=frozenset({'attendance:write','attendance:calculate'}))
 r=await s.client.post(BASE,json=body(s,scenario='leave_quota',method='actual_year_split'));assert r.status_code==201
 v=r.json();assert not v['consumer_supported'] and (await enable(s,v)).status_code==404
 assert not (await s.db.execute(select(AttendanceDayEvent))).scalars().all()
 r=await s.client.post(BASE,json=body(s));assert r.status_code==201;v=r.json()
 a=await enable(s,v);assert a.status_code==200,a.text;v=a.json()
 assert (await enable(s,v)).json()['idempotent']
 r=await s.client.post(BASE,json=body(s));assert r.status_code==201
 assert (await enable(s,r.json())).status_code==404
 preview=await s.client.post(BASE+'/preview',json={'employee_id':s.people[0].id,'work_date':'2026-10-20'})
 assert preview.status_code==200 and preview.json()['selected']['id']==v['id']
 newer=body(s,scope_type='company',scope_values=[]);newer.update(plan_id=v['plan_id'],effective_from='2026-10-21',effective_to='2026-10-21')
 r=await s.client.post(BASE,json=newer);assert r.status_code==201
 assert (await enable(s,r.json())).status_code==200
 # 原版本、范围和日期保留；新版本通过起始日接替，而非修改原记录。
 old=await s.db.get(AttendanceDayVersion,v['id']);assert old.snapshot['scope_type']=='employee' and str(old.effective_to)=='2026-10-21'

async def prepare(s,scope_type='employee',scope_values=None):
 payload=body(s);payload.update(scope_type=scope_type,scope_values=scope_values if scope_values is not None else [s.eid])
 # 首日方案只覆盖20日，21日跨日尾段仍回查20日来源，不重复计算。
 payload['effective_to']='2026-10-20'
 r=await s.client.post(BASE,json=payload);assert r.status_code==201,r.text
 r=await enable(s,r.json());assert r.status_code==200,r.text
 return r.json()

async def night_cards(s):
 for p in (await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==D))).scalars():
  p.punch_minute=1080 if p.punch_type=='punch_in' else 1560
 await s.db.commit()

@pytest.mark.asyncio
async def test_crossday_start_rule_reference_tail_once_cancel_and_neighbor_stale(approved):
 s=approved;await night_cards(s);v=await prepare(s);await s.create('22:00','02:00','4')
 r=await s.recalc();assert r.status_code==200,r.text
 d=await day(s);assert d.workday_ot_minutes==240 and d.overtime_basis['accepted_intervals']==[[1320,1560]]
 assert d.overtime_basis['ownership']['version_id']==v['id'] and len(d.rule_version)<=32
 detail=await s.client.get(f'/api/v1/attendance/records/{d.id}/detail');assert detail.status_code==200,detail.text
 assert detail.json()['punches'][-1]['time']=='次日 02:00' and detail.json()['specials_by_type']['overtime'][0]['end_time']=='次日 02:00'
 tomorrow=(await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==D+timedelta(days=1)).execution_options(populate_existing=True))).scalar_one()
 assert tomorrow.workday_ot_minutes==0
 before=d.input_signature
 next_shift=AttendanceShift(code='otx_neighbor',name='合成相邻班',start_minute=480,end_minute=1020,status='active');s.db.add(next_shift);await s.db.flush()
 schedule=(await s.db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D+timedelta(days=1)))).scalar_one();schedule.shift_id=next_shift.id;await s.db.commit()
 assert (await s.calc()).status_code==409
 r=await s.recalc('2026-10-20','2026-10-21');assert r.status_code==200,r.text
 assert (await day(s)).input_signature!=before
 from app.models.attendance import AttendanceSpecial
 rec=(await s.db.execute(select(AttendanceSpecial).where(AttendanceSpecial.employee_id==s.eid,AttendanceSpecial.status=='approved'))).scalar_one()
 assert (await s.client.post(f'/api/v1/attendance/overtime-records/{rec.id}/cancel',json={'reason':'取消合成跨日加班'})).status_code==200
 assert (await s.recalc()).status_code==200 and (await day(s)).workday_ot_minutes==0

@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['missing_neighbor','overlap_schedule','overlap_punch','clock_wrap','source_overlaps_next'])
async def test_ambiguity_blocks_without_any_daily_writes(approved,damage):
 s=approved;await night_cards(s);await prepare(s)
 await s.create('22:00','12:00','14') if damage=='source_overlaps_next' else await s.create('22:00','02:00','4')
 if damage=='missing_neighbor':
  from sqlalchemy import delete
  await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D-timedelta(days=1)))
 elif damage=='overlap_schedule':
  shift=AttendanceShift(code='otx_night',name='合成夜班',start_minute=1320,end_minute=1860,status='active');s.db.add(shift);await s.db.flush()
  own=(await s.db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==D))).scalar_one();own.shift_id=shift.id
  original=await s.db.get(AttendanceShift,s.shiftid);original.start_minute=360
 elif damage=='overlap_punch':
  s.db.add(PunchRecord(employee_id=s.eid,work_date=D+timedelta(days=1),punch_type='punch_in',punch_minute=60,source_system='isolated',external_id='otx-conflict',content_hash='c'*64))
 else:
  for p in (await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==D,PunchRecord.punch_type=='punch_out'))).scalars():p.punch_minute=120 if damage=='clock_wrap' else 2160
 await s.db.commit()
 before=[(r.id,r.input_signature,str(r.calculated_at)) for r in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id))).scalars()]
 res=await s.recalc();assert res.status_code==404,res.text
 after=[(r.id,r.input_signature,str(r.calculated_at)) for r in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
 assert before==after


@pytest.mark.asyncio
async def test_company_fallback_employee_priority_stop_never_falls_back(approved):
 s=approved;await night_cards(s)
 await prepare(s,'company',[]);v=await prepare(s)
 await s.create('22:00','02:00','4')
 r=await s.recalc();assert r.status_code==200,r.text
 d=await day(s);assert d.overtime_basis['ownership']['version_id']==v['id']
 r=await enable(s,v,'stopped');assert r.status_code==200,r.text
 before=(d.input_signature,str(d.calculated_at))
 r=await s.recalc();assert r.status_code==404 and '暂停' in r.text,r.text
 d=await day(s);assert (d.input_signature,str(d.calculated_at))==before

@pytest.mark.asyncio
@pytest.mark.parametrize('approved',[date(2026,10,31),date(2026,12,31)],indirect=True)
async def test_month_year_tail_uses_start_date_rule_and_neighbor_inputs(approved,request):
 s=approved;anchor=request.node.callspec.params['approved']
 from app.models.attendance import HolidayCalendar
 s.db.add_all([HolidayCalendar(holiday_date=anchor,kind='workday',name='合成开始日工作日',year=anchor.year),HolidayCalendar(holiday_date=anchor+timedelta(days=1),kind='holiday',name='合成尾段节假日',year=(anchor+timedelta(days=1)).year)])
 for p in (await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==anchor))).scalars():p.punch_minute=1080 if p.punch_type=='punch_in' else 1560
 await s.db.commit()
 payload=body(s);payload.update(effective_from=str(anchor),effective_to=str(anchor))
 r=await s.client.post(BASE,json=payload);assert r.status_code==201,r.text
 r=await enable(s,r.json());assert r.status_code==200,r.text
 await s.create('22:00','02:00','4')
 r=await s.recalc(str(anchor),str(anchor+timedelta(days=1)));assert r.status_code==200,r.text
 allrows=(await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date.in_([anchor,anchor+timedelta(days=1)])).order_by(DailyAttendance.work_date).execution_options(populate_existing=True))).scalars().all()
 assert [r.workday_ot_minutes+r.restday_ot_minutes+r.holiday_ot_minutes for r in allrows]==[240,0]
 assert allrows[0].overtime_basis['scene']=='workday' and allrows[0].overtime_basis['ownership']['version_id']
 assert allrows[0].overtime_basis['ratio']=='1.500'


@pytest.mark.asyncio
async def test_corrupt_published_policy_blocks_and_preserves_daily(approved):
 s=approved;await night_cards(s);v=await prepare(s);await s.create('22:00','02:00','4')
 assert (await s.recalc()).status_code==200
 d=await day(s);before=(d.workday_ot_minutes,d.input_signature,str(d.calculated_at))
 record=await s.db.get(AttendanceDayVersion,v['id']);record.snapshot=['broken'];await s.db.commit()
 r=await s.client.get(BASE);assert r.status_code==404 and '无法核对' in r.text
 r=await s.recalc();assert r.status_code==404 and '归属方案无法核对' in r.text
 d=await day(s);assert (d.workday_ot_minutes,d.input_signature,str(d.calculated_at))==before


@pytest.mark.asyncio
async def test_two_real_connections_serialize_overlapping_activation(concurrent_requests,monkeypatch):
 import asyncio,json
 from sqlalchemy import text,delete,func
 from app.models.day_policy import AttendanceDayPlan
 from app.services import day_policies as service
 from tests.test_overtime_transactions import observe_wait
 s=concurrent_requests;a,_=await s.login(is_admin=True);b,_=await s.login(is_admin=True)
 created=[];first=None;second=None;release=asyncio.Event();entered=asyncio.Event();pids=[]
 try:
  for client in (a,b):
   payload=dict(value(),scope_type='company',scope_values=[],effective_from='2026-11-03',effective_to='2026-11-04')
   response=await client.post(BASE,json=payload);assert response.status_code==201,response.text;created.append(response.json())
  original=service.references
  async def paused(db,v):
   await original(db,v)
   if not entered.is_set():
    pids.append((await db.execute(text('SELECT pg_backend_pid()'))).scalar_one());entered.set();await release.wait()
  monkeypatch.setattr(service,'references',paused)
  async def activate(client,v):return await client.post(f"{BASE}/{v['id']}/enabled",json={'expected_digest':v['digest'],'expected_event_id':0})
  first=asyncio.create_task(activate(a,created[0]))
  try:
   await asyncio.wait_for(entered.wait(),10);second=asyncio.create_task(activate(b,created[1]));await observe_wait(s,pids[0])
  finally:
   release.set();responses=await asyncio.wait_for(asyncio.gather(*(task for task in (first,second) if task is not None),return_exceptions=True),15)
  assert sorted(r.status_code for r in responses)==[200,404],[r.text for r in responses]
  async with s.factory() as db:
   n=(await db.execute(select(func.count(AttendanceDayEvent.id)).where(AttendanceDayEvent.version_id.in_([v['id'] for v in created])))).scalar_one();assert n==1
  print(json.dumps({'proof':'DAY_POLICY_CONCURRENT_ACTIVATION','holder_pid':pids[0],'statuses':[r.status_code for r in responses],'events':n}))
 finally:
  release.set()
  async with s.factory() as db:
   ids=[v['id'] for v in created];plans=[v['plan_id'] for v in created]
   await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id.in_(ids)))
   await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.id.in_(ids)))
   await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id.in_(plans)));await db.commit()
