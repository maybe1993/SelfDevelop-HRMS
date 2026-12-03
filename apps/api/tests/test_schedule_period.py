"""完整周期预警：仅独立PostgreSQL合成资料。"""
from datetime import date,timedelta
from decimal import Decimal
from types import SimpleNamespace
import pytest,pytest_asyncio
from app.services.schedule_period_rules import threshold,summarize,complete_window,ids
from app.models.attendance import AttendancePeriod,ScheduleCompliance
from app.models.schedule_period import SchedulePeriodVersion
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
BASE='/api/v1/attendance/settings/period-warning-versions'
QUERY='/api/v1/attendance/schedule/period-warnings'
START=date(2026,11,26);END=date(2026,12,25)

@pytest.mark.parametrize('value,expected',[('0.1',6),('240.0',14400),('744',44640)])
def test_threshold(value,expected):assert threshold(value)==expected

@pytest.mark.parametrize('value',[None,True,240,'0','-1','744.1','1.01','NaN','Infinity'])
def test_bad_threshold(value):
 with pytest.raises(ValueError):threshold(value)

@pytest.mark.parametrize('value',['{bad', '[1,', 7])
def test_bad_period_scope_uses_clear_chinese_message(value):
 with pytest.raises(ValueError,match='考勤周期的适用名单无法核对，请联系HR检查周期设置'):ids(value)

def test_short_month_cross_year_and_ambiguous_boundaries():
 complete_window(SimpleNamespace(start_day=1,end_day=31,cross_month=False),date(2026,2,1),date(2026,2,28))
 complete_window(SimpleNamespace(start_day=26,end_day=56,cross_month=True),date(2026,12,26),date(2027,1,25))
 for p,a,b in [(SimpleNamespace(start_day=31,end_day=61,cross_month=True),date(2026,2,28),date(2026,3,30)),(SimpleNamespace(start_day=26,end_day=56,cross_month=True),START,date(2026,11,30))]:
  with pytest.raises(ValueError):complete_window(p,a,b)
 assert summarize([480]*30,14400,[])['status']=='ok'
 assert summarize([480]*30,14399,[])['status']=='exceeded'
 assert summarize([480,None],14400,[])['status']=='needs_review'
 assert summarize([480,None],400,[])['status']=='exceeded'

@pytest_asyncio.fixture
async def period_case(expanded):
 s=expanded;s.set_scope('company');eid=s.people[0].id
 p=AttendancePeriod(name='隔离跨月周期',start_day=26,end_day=56,cross_month=True,scope_type='department',scope_values='[%s]'%s.people[0].department_id,status='active',is_default=False)
 s.db.add(p);await s.db.commit()
 r=await s.client.post('/api/v1/attendance/shifts',json=dict(code=s.prefix+'periodday',name='隔离周期白班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780));assert r.status_code==201,r.text
 sid=r.json()['id']
 async def save(hours=240,patch=None):
  r=await s.client.post('/api/v1/attendance/settings/compliances',json=dict(name='隔离周期预警',period_warn_hours=hours,scope_type='employee',scope_values=[eid]));assert r.status_code==201,r.text
  src=r.json()['id'];d=(await s.client.get(f'{BASE}/sources/{src}')).json()['digest'];pd=(await s.client.get(f'{BASE}/periods/{p.id}')).json()['digest']
  return await s.client.post(BASE,json=dict(source_id=src,period_id=p.id,expected_digest=d,expected_period_digest=pd,start_date=str(START),end_date=str(END),employee_ids=[eid])|(patch or {})),src
 async def act(v,kind='enabled'):
  return await s.client.post(f"{BASE}/{v['id']}/action",json=dict(action=kind,expected_event_id=v['event_id'],reason='隔离明确启停周期预警'))
 async def assign(days=range(30),shift=None):
  return await s.client.post('/api/v1/attendance/schedule/assign',json=dict(items=[dict(employee_id=eid,work_date=str(START+timedelta(days=d)),shift_id=shift or sid) for d in days]))
 async def read(a='2026-11-01',b='2026-11-30'):
  r=await s.client.get(QUERY,params=dict(start_date=a,end_date=b));assert r.status_code==200,r.text
  return r.json()['items']
 yield SimpleNamespace(s=s,eid=eid,period=p,save=save,act=act,assign=assign,read=read,sid=sid)

@pytest.mark.asyncio
async def test_preview_crossmonth_full_period_equal_and_over_saves(period_case):
 o=period_case;r,src=await o.save();assert r.status_code==201,r.text;v=r.json()
 assert await o.read()==[];assert (await o.assign()).status_code==200
 assert (await o.act(v)).status_code==200
 row=(await o.read())[0];assert row['end_date']==str(END) and row['known_minutes']==14400 and row['status']=='ok'
 assert (await o.read('2026-12-01','2026-12-31'))[0]['known_minutes']==14400
 srcrow=await o.s.db.get(ScheduleCompliance,src);srcrow.period_warn_hours=Decimal('1');await o.s.db.commit()
 assert (await o.read())[0]['threshold_minutes']==14400
 v=(await o.act((await o.s.client.get(BASE)).json()[0],'stopped')).json()
 r,_=await o.save(239);assert r.status_code==201;assert (await o.act(r.json())).status_code==200
 r=await o.assign([29]);assert r.status_code==200 and r.json()['period_warnings'][0]['status']=='exceeded'

@pytest.mark.asyncio
async def test_cycle_clear_and_known_lower_bound(period_case):
 o=period_case;r,_=await o.save(1);assert (await o.act(r.json())).status_code==200
 r=await o.assign([0]);assert r.status_code==200 and r.json()['period_warnings'][0]['status']=='exceeded'
 row=(await o.read())[0];assert row['missing_days']==29
 r=await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],anchor_date=str(START),end_date=str(END),pattern=[o.sid]));assert r.status_code==200,r.text
 assert (await o.read())[0]['missing_days']==0
 r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date=str(START),end_date=str(END)));assert r.status_code==200
 assert r.json()['period_warnings'][0]['status']=='needs_review' and (await o.read())[0]['missing_days']==30

@pytest.mark.asyncio
async def test_period_change_requires_review_stop_allowed(period_case):
 o=period_case;r,_=await o.save();v=(await o.act(r.json())).json();await o.assign()
 o.period.exclude_employee_ids='[%s]'%o.eid;await o.s.db.commit()
 row=(await o.read())[0];assert row['status']=='needs_review' and row['known_minutes']==0
 assert (await o.assign([0])).status_code==200
 assert (await o.act(v,'stopped')).status_code==200
 assert await o.read()==[]
 assert (await o.act((await o.s.client.get(BASE)).json()[0])).status_code==404

@pytest.mark.asyncio
async def test_conflict_stale_event_validation_and_permission(period_case):
 o=period_case;r,_=await o.save();v=(await o.act(r.json())).json()
 r,_=await o.save();assert (await o.act(r.json())).status_code==409
 stale=dict(v,event_id=0);assert (await o.act(stale,'stopped')).status_code==409
 for patch in ({'employee_ids':[]},{'employee_ids':[True]},{'end_date':'2026-11-30'},{'expected_period_digest':'0'*64},{'employee_ids':[o.s.people[3].id]}):
  r,_=await o.save(patch=patch);assert r.status_code in (404,422),r.text
 o.s.set_scope('self');assert len(await o.read())==1
 assert (await o.s.client.get(BASE)).status_code==404
 assert (await o.s.client.get(QUERY,params=dict(start_date=str(START),end_date=str(END),employee_id=o.s.people[3].id))).status_code==404

@pytest.mark.asyncio
async def test_corrupt_scope_does_not_claim_clear_or_affect_other_dates(period_case):
 o=period_case;r,_=await o.save();v=r.json();assert (await o.act(v)).status_code==200
 row=await o.s.db.get(SchedulePeriodVersion,v['id']);row.employee_ids=None;await o.s.db.commit()
 assert all(x['status']=='needs_review' for x in await o.read())
 assert await o.read('2027-02-01','2027-02-28')==[]
 assert (await o.assign([0])).status_code==200

@pytest.mark.asyncio
async def test_corrupt_large_date_range_is_unknown_without_enumerating_days(period_case):
 o=period_case;r,_=await o.save();v=r.json();assert (await o.act(v)).status_code==200
 row=await o.s.db.get(SchedulePeriodVersion,v['id']);row.end_date=date(9999,12,31);await o.s.db.commit()
 result=(await o.read())[0]
 assert result['status']=='needs_review' and result['known_minutes'] is None and result['missing_days'] is None
 assert (await o.assign([0])).status_code==200

@pytest.mark.asyncio
async def test_crossnight_end_of_period_requires_explicit_schedule_day_plan(period_case):
 o=period_case;r,_=await o.save();assert (await o.act(r.json())).status_code==200;await o.assign()
 r=await o.s.client.post('/api/v1/attendance/shifts',json=dict(code=o.s.prefix+'periodnight',name='隔离周期末夜班',start_minute=1320,end_minute=360,end_day_offset=1));assert r.status_code==201,r.text
 assert (await o.assign([29],r.json()['id'])).status_code==200
 assert (await o.read())[0]['status']=='needs_review'
 from app.services import day_policies,day_policy_rules
 plan=await day_policies.save(o.s.db,plan_id=None,value=dict(day_policy_rules.DEFAULTS,scenario='schedule',method='schedule_day',scope_type='employee',scope_values=[o.eid],name='隔离周期排班归属'),start=START,end=END,actor=1)
 await day_policies.action(o.s.db,version_id=plan.id,kind='enabled',checksum=plan.digest,expected=0,actor=1);await o.s.db.commit()
 row=(await o.read())[0];assert row['status']=='ok' and row['known_minutes']==14400 and row['ownership_refs'][0]['date']==str(END)

@pytest.mark.asyncio
async def test_cross_month_blocking_limit_counts_both_months(period_case):
    o = period_case
    r, _ = await o.save(8, patch={'limit_action':'block'})
    version = (await o.act(r.json())).json()
    assert version['limit_action'] == 'block'
    assert (await o.assign([0])).status_code == 200
    over = await o.assign([29])
    assert over.status_code == 409 and over.json()['code'] == 'SCHEDULE_HOURS_LIMIT'
    # 旧夹具跨请求共用会话，按默认请求会话的异常处理回滚。
    await o.s.db.rollback()
    row = (await o.read())[0]
    assert row['known_minutes'] == 480 and row['missing_days'] == 29
