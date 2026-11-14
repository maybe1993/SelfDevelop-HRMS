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
from tests.test_overtime_intervals import approved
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
