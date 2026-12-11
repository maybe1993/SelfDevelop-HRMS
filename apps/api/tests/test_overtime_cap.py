"""周期加班预览；真实来源与日报只在服务器隔离数据库生成。"""
from datetime import date,datetime
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo
from copy import deepcopy
import pytest,pytest_asyncio
from sqlalchemy import select,delete,func
from app.models.attendance import AttendancePeriod,ScheduleCompliance,DailyAttendance,AttendanceSpecial,PunchRecord
from app.models.approval import FlowInstance,OvertimeApprovalEffect
from app.services import overtime_cap_rules as rules,overtime_cap_preview as service
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from tests.test_attendance_freshness import basis
from tests.test_overtime_intervals import approved, add_new_york_time
BASE='/api/v1/attendance/settings/overtime-cap-preview'
DAY=date(2026,10,20)

@pytest.mark.parametrize('value,expected',[('0.1',6),('2',120),('744',44640)])
def test_threshold(value,expected):assert rules.threshold(value)==expected

@pytest.mark.parametrize('value',[None,'0','-1','744.1','1.01','NaN','Infinity'])
def test_threshold_rejects_unknown(value):
 with pytest.raises(ValueError):rules.threshold(value)

@pytest.mark.parametrize('value', [None,[[True,30]],[[60,30]],[[0,1441]],[[1440,1500]],[[0,0]],'bad'])
def test_bad_actual_spans(value):
 with pytest.raises(ValueError):rules.spans(value)

def test_raw_union_not_rounded_and_unknown_never_under_limit():
 actual=rules.absolute(DAY,[[1080,1157]])
 apps=rules.absolute(DAY,[[1080,1200],[1140,1260]])
 r=rules.summary(actual,apps,180,[])
 assert (r['actual_minutes'],r['application_minutes'],r['overlap_minutes'],r['total_minutes'])==(77,180,77,180)
 assert r['status']=='within_preview'
 assert rules.summary(actual,apps,179,[])['status']=='exceeded'
 r=rules.summary(actual,apps,179,['missing'])
 assert r['total_minutes'] is None and r['status']=='needs_review' and r['known_exceeded']

def test_cross_owner_boundary_cannot_double_claim():
 a=rules.absolute(DAY,rules.spans([[1320,1560]],cross=True))
 b=rules.absolute(date(2026,10,21),[[0,120]])
 assert rules.minutes(a+b)==240
 assert rules.cross_owner_conflict({DAY:a,date(2026,10,21):b})
 assert not rules.cross_owner_conflict({DAY:a,date(2026,10,21):rules.absolute(date(2026,10,21),[[120,180]])})


def test_week_month_cap_counts_fall_back_interval_and_keeps_two_punch_instants():
 from types import SimpleNamespace
 from app.services import overtime_cap_utc
 day=date(2026,11,1)
 history=SimpleNamespace(id=15,group_id=4,timezone='America/New_York',effective_date=day)
 clock=overtime_cap_utc.EmployeeClock({day:history},timed=True)
 application=clock.wall(day,rules.absolute(day,[[30,150]]))
 punch=[['2026-11-01T05:30:00+00:00','2026-11-01T06:30:00+00:00']]
 proof=dict(policy='attendance-ot-punch-utc-v1',judge_mode='punch_only',raw_minutes=60,
  group_timezone_history_id=history.id,local_timezone=history.timezone,timezone_history=['group-timezone-v1',15,4,history.timezone,str(day)],
  punch_incomplete=False,punch_utc_intervals=punch,net_punch_utc_intervals=punch,rest_utc_intervals=[],planned_utc_intervals=[])
 actual=clock.daily(day,proof,{'judge_mode':'punch_only'},None)
 result=rules.summary(actual,application,180,[],scale=clock.scale)
 assert (result['actual_minutes'],result['application_minutes'],result['overlap_minutes'],result['total_minutes'])==(60,180,60,180)
 with pytest.raises(ValueError,match='出现了两次'):
  clock.wall(day,rules.absolute(day,[[90,150]]))


def test_caps_do_not_place_net_surplus_minutes_into_an_invented_actual_interval():
 from app.services.overtime_cap_utc import _punch_only
 punch=[['2026-10-20T15:00:00+00:00','2026-10-20T23:30:00+00:00']]
 proof=dict(raw_minutes=30,punch_incomplete=False,punch_utc_intervals=punch,net_punch_utc_intervals=punch,
  rest_utc_intervals=[],planned_utc_intervals=[['2026-10-20T14:00:00+00:00','2026-10-20T22:00:00+00:00']])
 with pytest.raises(ValueError,match='无法确定哪些时刻'):_punch_only(proof)

@pytest_asyncio.fixture
async def cap(approved):
 s=approved
 await s.db.execute(delete(AttendancePeriod))
 p=AttendancePeriod(name='cap-'+uuid4().hex[:12],start_day=20,end_day=20,cross_month=False,scope_type='all',is_default=True,status='active')
 c=ScheduleCompliance(name='cap-'+uuid4().hex[:12],ot_block_hours=Decimal('2'),status='active')
 s.db.add_all([p,c]);await s.db.commit();await s.db.refresh(p);await s.db.refresh(c)
 payload=dict(source_id=c.id,period_id=p.id,employee_ids=[s.eid],start_date=str(DAY),end_date=str(DAY))
 async def preview(patch=None):return await s.client.post(BASE,json=payload|(patch or {}))
 s.preview=preview;s.cap_source=c;s.cap_period=p
 yield s

@pytest.mark.asyncio
async def test_real_raw77_effective60_pending_union_and_equal_no_writes(cap):
 s=cap;await s.create();assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 await s.create('19:00','21:00',approve=False)
 before=await s.db.scalar(select(func.count()).select_from(FlowInstance))
 r=await s.preview();assert r.status_code==200,r.text
 row=r.json()['items'][0]
 assert r.json()['preview_only'] and row['status']=='exceeded'
 assert (row['actual_minutes'],row['application_minutes'],row['overlap_minutes'],row['total_minutes'])==(77,180,77,180)
 assert await s.db.scalar(select(func.count()).select_from(FlowInstance))==before
 s.cap_source.ot_block_hours=Decimal('3');await s.db.commit()
 row=(await s.preview()).json()['items'][0];assert row['status']=='within_preview' and row['total_minutes']==180
 # Preview itself does not prevent another request or change its pending state.
 iid=await s.create('21:00','22:00','1',approve=False)
 assert (await s.db.get(FlowInstance,iid)).status=='pending'

@pytest.mark.asyncio
async def test_missing_actual_keeps_known_applications(cap):
 s=cap;await s.create(approve=False)
 row=(await s.preview()).json()['items'][0]
 assert row['status']=='needs_review' and row['total_minutes'] is None and row['known_minutes']==120
 assert row['days'][0]['actual_minutes'] is None

@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['freshness','receipt','payload','raw','intervals','period'])
async def test_unknown_never_reported_within(cap,damage):
 s=cap;iid=await s.create();assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 if damage=='freshness':await s.create('20:00','21:00','1')
 elif damage=='receipt':await s.db.delete(await s.db.get(OvertimeApprovalEffect,iid))
 elif damage=='payload':
  i=await s.db.get(FlowInstance,iid);f=deepcopy(i.form_snapshot);f['start_time']='17:00';i.form_snapshot=f
 elif damage=='period':s.cap_period.exclude_employee_ids='[%s]'%s.eid
 else:
  d=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==DAY))
  f=deepcopy(d.overtime_basis)
  if damage=='raw':f['raw_minutes']=60
  else:f.pop('accepted_intervals',None)
  d.overtime_basis=f
 await s.db.commit()
 r=await s.preview();assert r.status_code==200,r.text
 row=r.json()['items'][0];assert row['status']=='needs_review' and row['total_minutes'] is None and row['issues']

@pytest.mark.asyncio
async def test_cancelled_approved_source_excluded_and_future_only_known(cap,monkeypatch):
 s=cap;iid=await s.create()
 r=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))
 assert (await s.client.post(f'/api/v1/attendance/overtime-records/{r.id}/cancel',json={'reason':'isolated cancel'})).status_code==200
 monkeypatch.setattr(service,'now',lambda:datetime(2026,10,19,12,tzinfo=ZoneInfo('Asia/Shanghai')))
 await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==DAY))
 await s.db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==DAY));await s.db.commit()
 await s.create('19:00','21:00',approve=False)
 row=(await s.preview()).json()['items'][0]
 assert row['status']=='within_preview' and row['total_minutes']==120 and row['actual_minutes']==0,row

@pytest.mark.asyncio
async def test_crossday_pending_requires_explicit_ownership(cap,monkeypatch):
 s=cap;await s.create('22:00','02:00','4',approve=False)
 monkeypatch.setattr(service,'now',lambda:datetime(2026,10,19,12,tzinfo=ZoneInfo('Asia/Shanghai')))
 row=(await s.preview()).json()['items'][0]
 assert row['status']=='needs_review' and row['total_minutes'] is None
 assert any('归属' in m for m in row['issues'])

@pytest.mark.asyncio
async def test_explicit_scope_complete_window_and_permissions(cap):
 s=cap
 for patch in ({'employee_ids':[]},{'employee_ids':[True]},{'employee_ids':[99999999]},{'end_date':'2026-10-21'},{'source_id':99999999}):
  assert (await s.preview(patch)).status_code in (404,422)
 from app.main import app
 from app.api.deps import get_current_principal
 from app.services.permissions import Principal
 app.dependency_overrides[get_current_principal]=lambda:Principal(1,'isolated',s.eid,frozenset({'attendance:write'}),scopes=(('self',frozenset()),))
 assert (await s.preview()).status_code==404
 app.dependency_overrides[get_current_principal]=lambda:Principal(1,'isolated',s.eid,frozenset({'attendance:read'}),scopes=(('company',frozenset()),))
 assert (await s.preview()).status_code==403

@pytest.mark.asyncio
async def test_future_report_or_punch_is_not_actual_zero(cap,monkeypatch):
 s=cap
 monkeypatch.setattr(service,'now',lambda:datetime(2026,10,19,12,tzinfo=ZoneInfo('Asia/Shanghai')))
 row=(await s.preview()).json()['items'][0]
 assert row['status']=='needs_review' and row['total_minutes'] is None
 assert any('未来日期存在' in m for m in row['issues'])

@pytest.mark.asyncio
async def test_enabled_crossnight_start_period_tail_not_counted_twice(cap):
 from tests.test_day_policies import prepare,night_cards,enable
 s=cap;await night_cards(s);v=await prepare(s)
 await s.create('22:00','02:00','4')
 assert (await s.recalc()).status_code==200
 row=(await s.preview()).json()['items'][0]
 assert row['total_minutes']==240 and row['actual_minutes']==240 and row['application_minutes']==240,row
 # 次日周期不重复计前一日申请；完整日报为0原始分钟。
 s.cap_period.start_day=21;s.cap_period.end_day=21;await s.db.commit()
 patch=dict(start_date='2026-10-21',end_date='2026-10-21')
 row=(await s.preview(patch)).json()['items'][0]
 assert row['total_minutes']==0 and row['application_minutes']==0,row
 # 次日另一份申请认领同一物理时间，不能给出未超过结论。
 r=await s.client.post('/api/v1/my/requests',json=dict(request_type='overtime',title='相邻归属冲突',request_id=str(uuid4()),detail=dict(ot_date='2026-10-21',start_time='00:00',end_time='01:00',hours='1',ot_kind='workday')))
 assert r.status_code==201,r.text
 row=(await s.preview(patch)).json()['items'][0]
 assert row['status']=='needs_review' and any('重叠' in i for i in row['issues']),row
 assert (await enable(s,v,'stopped')).status_code==200
 s.cap_period.start_day=20;s.cap_period.end_day=20;await s.db.commit()
 row=(await s.preview(dict(start_date=str(DAY),end_date=str(DAY)))).json()['items'][0]
 assert row['status']=='needs_review' and row['total_minutes'] is None

# 明确启用的申请上限；预览旧用例不启用，因此保持只读口径。
from app.services.overtime_cap import reduction
FORCE='/api/v1/attendance/settings/overtime-cap-versions'

@pytest.mark.parametrize('old,new,expected',[
 (('18:00','22:00'),('19:00','21:00'),True),
 (('22:00','02:00'),('23:00','01:00'),True),
 (('18:00','22:00'),('18:00','22:00'),False),
 (('18:00','22:00'),('17:00','20:00'),False),
 (('18:00','22:00'),('20:00','23:00'),False),
])
def test_provable_shortening(old,new,expected):
 detail=lambda p:dict(ot_date=str(DAY),start_time=p[0],end_time=p[1])
 assert reduction(detail(old),detail(new))==expected

async def force_save(s,patch=None):
 body=dict(source_id=s.cap_source.id,period_id=s.cap_period.id,employee_ids=[s.eid],start_date=str(DAY),end_date=str(DAY))|(patch or {})
 p=await s.client.post(FORCE+'/preview',json=body);assert p.status_code==200,p.text
 r=await s.client.post(FORCE,json=body|dict(expected_review_digest=p.json()['review_digest']));assert r.status_code==201,r.text
 return r.json()

async def force_action(s,v,kind='enabled',patch=None):
 proof=None
 if kind=='enabled':
  p=await s.client.post(f"{FORCE}/{v['id']}/preview",json={});assert p.status_code==200,p.text;proof=p.json()['review_digest']
 return await s.client.post(f"{FORCE}/{v['id']}/action",json=dict(action=kind,expected_event_id=v['event_id'],expected_review_digest=proof,reason='isolated explicit cap')|(patch or {}))

async def cap_request(s,a='19:00',b='21:00',hours='2',request_id=None):
 return await s.client.post('/api/v1/my/requests',json=dict(request_type='overtime',title='隔离上限申请',request_id=request_id or str(uuid4()),detail=dict(ot_date=str(DAY),start_time=a,end_time=b,hours=hours,ot_kind='workday')))

async def act_cap(s,iid,action='approve'):
 from app.models.approval import FlowNodeInstance
 n=await s.db.scalar(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid,FlowNodeInstance.status=='pending'))
 assert n is not None
 return await s.client.post(f'/api/v1/my/todo/{n.id}/act',json=dict(action=action))

@pytest.mark.asyncio
async def test_cap_draft_no_effect_equal_union_and_atomic_block(cap):
 s=cap;await s.create();assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 v=await force_save(s)
 # 保存草稿不拦申请；批准来源仍只一份。
 r=await cap_request(s);assert r.status_code==201
 iid=r.json()['instance_id']
 r=await force_action(s,v);assert r.status_code==200,r.text;v=r.json()
 # 原申请18至20与待批19至21并集180，当前超120，启用不改旧单。
 before=await s.db.scalar(select(func.count()).select_from(FlowInstance))
 r=await cap_request(s,'21:00','22:00','1');assert r.status_code==409 and '超过120分钟' in r.text
 assert await s.db.scalar(select(func.count()).select_from(FlowInstance))==before
 r=await act_cap(s,iid);assert r.status_code==409,r.text
 i=await s.db.get(FlowInstance,iid);assert i.status=='pending' and i.action_count==0
 # 允许撤回并释放申请占用；重叠申请在120边界仍可提交。
 assert (await s.client.post(f'/api/v1/my/requests/{iid}/withdraw',json={})).status_code==200
 r=await cap_request(s,'18:00','20:00');assert r.status_code==201,r.text
 # 来源改为1小时不追改已保存的2小时版本。
 await s.db.refresh(s.cap_source);s.cap_source.ot_block_hours=Decimal('1');await s.db.commit()
 assert (await cap_request(s,'18:00','20:00')).status_code==201
 assert (await force_action(s,v,'stopped')).status_code==200
 assert (await cap_request(s,'21:00','22:00','1')).status_code==201

@pytest.mark.asyncio
@pytest.mark.parametrize('overseas', [False, True])
async def test_cap_final_rechecks_existing_pending_and_cancel_allowed(cap, overseas):
 s=cap
 if overseas:await add_new_york_time(s,DAY)
 await s.create();assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 reviewed=(await s.preview()).json()['items'][0]
 assert (reviewed['actual_minutes'],reviewed['application_minutes'],reviewed['overlap_minutes'],reviewed['total_minutes'])==(77,120,77,120)
 r=await cap_request(s,'18:00','20:00');iid=r.json()['instance_id']
 v=(await force_action(s,await force_save(s))).json()
 r=await act_cap(s,iid);assert r.status_code==200,r.text
 inst=await s.db.get(FlowInstance,iid);assert inst.form_snapshot['_overtime_cap_approval']['version_id']==v['id']
 assert (await s.client.post(f"{FORCE}/{v['id']}/preview",json={})).json()['items'][0]['status']=='needs_review'
 # 生效导致日报过期，继续提交不当成0；旧单取消不受上限阻挡。
 assert (await cap_request(s,'18:00','19:00','1')).status_code==409
 row=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))
 assert (await s.client.post(f'/api/v1/attendance/overtime-records/{row.id}/cancel',json={'reason':'isolated release'})).status_code==200

@pytest.mark.asyncio
async def test_cap_unknown_enable_conflict_and_stale_preview(cap):
 s=cap;v=await force_save(s)
 assert (await force_action(s,v)).status_code==404
 assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 r=await force_action(s,v,patch={'expected_review_digest':'0'*64});assert r.status_code==404
 r=await force_action(s,v);assert r.status_code==200,r.text;v=r.json()
 other=await force_save(s)
 assert (await force_action(s,other)).status_code==404
 assert (await force_action(s,v,'stopped')).status_code==200
 assert (await force_action(s,other)).status_code==200

@pytest.mark.asyncio
async def test_cap_rejected_shrink_allowed_but_final_still_checks(cap):
 s=cap;await s.create();assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 r=await cap_request(s,'18:00','22:00','4');iid=r.json()['instance_id']
 assert (await act_cap(s,iid,'reject')).status_code==200
 v=(await force_action(s,await force_save(s))).json()
 r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={'detail':{'start_time':'19:00','end_time':'21:00','hours':'2'}})
 assert r.status_code==200,r.text
 inst=await s.db.get(FlowInstance,iid);assert inst.form_snapshot['_overtime_cap_submit']['decision']=='shortened_resubmission'
 assert (await act_cap(s,iid)).status_code==409
 # 驳回仍可处理；移动时段虽然等长或变短，但不属严格子区间，不能借此绕过。
 assert (await act_cap(s,iid,'reject')).status_code==200
 r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={'detail':{'start_time':'21:00','end_time':'22:00','hours':'1'}})
 assert r.status_code==409,r.text
 assert (await s.db.get(FlowInstance,iid)).status=='rejected'

@pytest.mark.asyncio
async def test_cap_bad_period_or_scope_blocks_related_not_unrelated_and_stop_recovers(cap):
 from app.models.overtime_cap import OvertimeCapVersion
 s=cap;assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 v=(await force_action(s,await force_save(s))).json()
 row=await s.db.get(OvertimeCapVersion,v['id']);row.employee_ids=['bad'];await s.db.commit()
 assert (await cap_request(s)).status_code==409
 # 损坏名单仍允许HR明确停止，不依赖坏名单推定范围。
 r=await s.client.post(f"{FORCE}/{v['id']}/action",json=dict(action='stopped',expected_event_id=v['event_id'],reason='isolated stop damaged scope'))
 assert r.status_code==200,r.text
 assert (await cap_request(s)).status_code==201

@pytest.mark.asyncio
async def test_cap_auto_approval_path_cannot_bypass(cap):
 from app.models.approval import FlowTemplateVersion,FlowTemplate
 s=cap;assert (await s.recalc(str(DAY),str(DAY))).status_code==200
 v=(await force_action(s,await force_save(s))).json()
 t=await s.db.scalar(select(FlowTemplate).where(FlowTemplate.business_type=='overtime'))
 definition=await s.db.get(FlowTemplateVersion,t.current_version_id)
 definition.definition={'nodes':[{'id':'end','type':'end'}]};await s.db.commit()
 assert (await cap_request(s,'18:00','21:00','3')).status_code==409
 # 等于边界在申请和自动完成两处都通过，只生成一次凭据。
 r=await cap_request(s,'18:00','20:00');assert r.status_code==201,r.text
 i=await s.db.get(FlowInstance,r.json()['instance_id']);assert i.status=='approved' and '_overtime_cap_approval' in i.form_snapshot

from tests.test_hs02_sessions import accounts
from tests.test_request_contract import concurrent_requests
from tests.test_overtime_transactions import overtime_transactions,observe_wait

@pytest.mark.asyncio
async def test_cap_independent_transactions_wait_and_do_not_overbook(overtime_transactions,monkeypatch):
 from app.services import overtime_cap_preview
 monkeypatch.setattr(overtime_cap_preview,'now',lambda:datetime(2026,12,6,12,tzinfo=ZoneInfo('Asia/Shanghai')))
 import asyncio
 from sqlalchemy import text
 from app.models.system import User
 from app.models.overtime_cap import OvertimeCapVersion,OvertimeCapEvent
 from app.services import overtime_cap as service
 s=overtime_transactions;a,_=await s.login();b,_=await s.login();admin,_=await s.login(is_admin=True)
 async with s.factory() as db:eid=(await db.get(User,s.uid)).employee_id
 r=await admin.post('/api/v1/attendance/settings/compliances',json=dict(name='并发上限-'+uuid4().hex,ot_block_hours=3));assert r.status_code==201;sid=r.json()['id']
 r=await admin.post('/api/v1/attendance/settings/periods',json=dict(name='并发周期-'+uuid4().hex,start_day=7,end_day=7,cross_month=False,is_default=True,scope_type='all'));assert r.status_code==201;pid=r.json()['id']
 try:
  body=dict(source_id=sid,period_id=pid,employee_ids=[eid],start_date='2026-12-07',end_date='2026-12-07')
  r=await admin.post(FORCE+'/preview',json=body);assert r.status_code==200,r.text
  r=await admin.post(FORCE,json=body|dict(expected_review_digest=r.json()['review_digest']));assert r.status_code==201;v=r.json()
  r=await admin.post(f"{FORCE}/{v['id']}/preview",json={});assert r.status_code==200
  r=await admin.post(f"{FORCE}/{v['id']}/action",json=dict(action='enabled',expected_event_id=0,expected_review_digest=r.json()['review_digest'],reason='isolated concurrency'));assert r.status_code==200,r.text
  original=service.check;entered,release=asyncio.Event(),asyncio.Event();pids=[]
  async def pause(db,*args,**kw):
   proof=await original(db,*args,**kw)
   if not entered.is_set():pids.append(await db.scalar(text('SELECT pg_backend_pid()')));entered.set();await release.wait()
   return proof
  monkeypatch.setattr(service,'check',pause)
  def payload(start,end):return dict(request_type='overtime',title='独立事务上限',request_id=str(uuid4()),detail=dict(ot_date='2026-12-07',start_time=start,end_time=end,hours='2',ot_kind='workday'))
  first=asyncio.create_task(a.post('/api/v1/my/requests',json=payload('18:00','20:00')));second=None
  try:
   await asyncio.wait_for(entered.wait(),10)
   second=asyncio.create_task(b.post('/api/v1/my/requests',json=payload('20:00','22:00')))
   await observe_wait(s,pids[0])
  finally:
   release.set();results=await asyncio.wait_for(asyncio.gather(*(t for t in (first,second) if t),return_exceptions=True),20)
  assert sorted(r.status_code for r in results)==[201,409],[r.text for r in results]
  async with s.factory() as db:
   rows=(await db.scalars(select(FlowInstance).where(FlowInstance.business_type=='overtime',FlowInstance.applicant_id==s.uid))).all()
   assert len(rows)==1 and rows[0].status=='pending'
   assert rows[0].form_snapshot['_overtime_cap_submit']['total_minutes']==120
 finally:
  async with s.factory() as db:
   vids=select(OvertimeCapVersion.id).where(OvertimeCapVersion.source_id==sid)
   await db.execute(delete(OvertimeCapEvent).where(OvertimeCapEvent.version_id.in_(vids)))
   await db.execute(delete(OvertimeCapVersion).where(OvertimeCapVersion.source_id==sid))
   await db.execute(delete(ScheduleCompliance).where(ScheduleCompliance.id==sid));await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id==pid));await db.commit()

@pytest.mark.asyncio
async def test_cap_crossnight_start_period_and_unrelated_date(cap):
 from tests.test_day_policies import prepare,night_cards
 s=cap;await night_cards(s);await prepare(s);await s.create('22:00','02:00','4')
 assert (await s.recalc()).status_code==200
 s.cap_source.ot_block_hours=Decimal('4');await s.db.commit()
 v=(await force_action(s,await force_save(s))).json()
 r=await cap_request(s,'23:00','03:00','4');assert r.status_code==409 and '超过240分钟' in r.text
 # 日期范围外不把版本扩大成全月。
 r=await s.client.post('/api/v1/my/requests',json=dict(request_type='overtime',title='范围外普通申请',request_id=str(uuid4()),detail=dict(ot_date='2026-10-25',start_time='18:00',end_time='20:00',hours='2',ot_kind='workday')))
 assert r.status_code==201,r.text

@pytest.mark.asyncio
async def test_cap_source_change_invalidates_save_and_management_permissions(cap):
 from app.main import app
 from app.api.deps import get_current_principal
 from app.services.permissions import Principal
 s=cap;body=dict(source_id=s.cap_source.id,period_id=s.cap_period.id,employee_ids=[s.eid],start_date=str(DAY),end_date=str(DAY))
 p=await s.client.post(FORCE+'/preview',json=body);assert p.status_code==200
 s.cap_source.ot_block_hours=Decimal('3');await s.db.commit()
 r=await s.client.post(FORCE,json=body|dict(expected_review_digest=p.json()['review_digest']));assert r.status_code==404
 app.dependency_overrides[get_current_principal]=lambda:Principal(1,'isolated',s.eid,frozenset({'attendance:read'}),scopes=(('company',frozenset()),))
 assert (await s.client.get(FORCE)).status_code==403
 assert (await s.client.post(FORCE+'/preview',json=body)).status_code==403
 app.dependency_overrides[get_current_principal]=lambda:Principal(1,'isolated',s.eid,frozenset({'attendance:write'}),scopes=(('self',frozenset()),))
 assert (await s.client.get(FORCE)).status_code==404
