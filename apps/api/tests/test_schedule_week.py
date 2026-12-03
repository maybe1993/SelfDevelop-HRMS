"""每周排班工时：独立 PostgreSQL 中核对提醒和禁止保存。"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
import pytest,pytest_asyncio
from app.services.schedule_week_rules import monday,threshold,summarize
from app.models.schedule_week import ScheduleWeekVersion
from app.models.attendance import ScheduleCompliance
from app.services.rule_versions import digest
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
BASE='/api/v1/attendance/settings/weekly-warning-versions'
QUERY='/api/v1/attendance/schedule/weekly-warnings'

@pytest.mark.parametrize('value,expected',[('0.1',6),('48.0',2880),('168',10080)])
def test_threshold_minutes(value,expected):assert threshold(value)==expected

@pytest.mark.parametrize('value',[None,True,48,'0','-1','168.1','1.01','NaN','Infinity'])
def test_bad_threshold(value):
 with pytest.raises(ValueError):threshold(value)

def test_week_boundary_and_incomplete_is_not_clear():
 assert monday(date(2027,1,3))==date(2026,12,28)
 assert summarize([480]*6+[0],2880,[])['status']=='ok'
 assert summarize([480]*7,2880,[])['status']=='exceeded'
 assert summarize([480]*5+[0,None],2880,[])['status']=='needs_review'
 assert summarize([480]*6+[None],2800,[])['status']=='exceeded'

@pytest_asyncio.fixture
async def week(expanded):
 s=expanded;s.set_scope('company');eid=s.people[0].id
 async def shift(kind='fixed',code='day',start=540,end=1080):
  r=await s.client.post('/api/v1/attendance/shifts',json=dict(code=s.prefix+code,name='隔离周班',shift_kind=kind,start_minute=start,end_minute=end,break_start_minute=720 if kind=='fixed' else None,break_end_minute=780 if kind=='fixed' else None));assert r.status_code in (200,201),r.text
  return r.json()['id']
 sid=await shift();rest=await shift('rest','rest',0,0)
 async def save(hours=48, **options):
  r=await s.client.post('/api/v1/attendance/settings/compliances',json=dict(name='隔离每周预警',weekly_warn_hours=hours,scope_type='employee',scope_values=[eid]));assert r.status_code==201,r.text
  src=r.json()['id'];d=(await s.client.get(f'{BASE}/sources/{src}')).json()['digest']
  r=await s.client.post(BASE,json=dict(source_id=src,expected_digest=d,start_date='2026-11-09',end_date='2026-11-15',employee_ids=[eid],**options));assert r.status_code==201,r.text
  return r.json(),src
 async def act(v,action='enabled'):
  return await s.client.post(f"{BASE}/{v['id']}/action",json=dict(action=action,expected_event_id=v['event_id'],reason='隔离明确启停周预警'))
 async def assign(days):
  return await s.client.post('/api/v1/attendance/schedule/assign',json={'items':[dict(employee_id=eid,work_date=f'2026-11-{d:02}',shift_id=sh) for d,sh in days]})
 async def read():
  r=await s.client.get(QUERY,params=dict(start_date='2026-11-09',end_date='2026-11-15'));assert r.status_code==200,r.text
  return r.json()['items']
 yield SimpleNamespace(s=s,eid=eid,sid=sid,rest=rest,save=save,act=act,assign=assign,read=read,shift=shift)

@pytest.mark.asyncio
async def test_preview_not_automatic_equal_and_over_limit_saves(week):
 o=week;v,_=await o.save();assert await o.read()==[]
 assert (await o.assign([(d,o.sid) for d in range(9,15)]+[(15,o.rest)])).status_code==200
 assert (await o.act(v)).status_code==200
 row=(await o.read())[0];assert row['status']=='ok' and row['known_minutes']==2880
 r=await o.assign([(15,o.sid)]);assert r.status_code==200 and r.json()['weekly_warnings'][0]['status']=='exceeded'
 assert (await o.read())[0]['known_minutes']==3360

@pytest.mark.asyncio
async def test_incomplete_cycle_and_clear_are_honest(week):
 o=week;v,_=await o.save();assert (await o.act(v)).status_code==200
 r=await o.assign([(9,o.sid)]);assert r.status_code==200 and r.json()['weekly_warnings'][0]['missing_days']==6
 r=await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],anchor_date='2026-11-09',end_date='2026-11-15',pattern=[o.sid,o.rest]));assert r.status_code==200,r.text
 assert (await o.read())[0]['status']=='ok'
 r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-11-10',end_date='2026-11-10'));assert r.status_code==200
 assert (await o.read())[0]['status']=='needs_review'

@pytest.mark.asyncio
async def test_version_conflict_stop_source_immutable_and_validation(week):
 o=week;v,src=await o.save();r=await o.act(v);assert r.status_code==200;v=r.json()
 second,_=await o.save();assert (await o.act(second)).status_code==409
 source=await o.s.db.get(ScheduleCompliance,src);source.weekly_warn_hours=Decimal('1');await o.s.db.commit()
 assert (await o.read())[0]['threshold_minutes']==2880
 r=await o.act(v,'stopped');assert r.status_code==200 and len(r.json()['history'])==2
 assert await o.read()==[]
 for patch in ({'employee_ids':[]},{'employee_ids':[True]},{'start_date':'2026-11-10'}):
  d=(await o.s.client.get(f'{BASE}/sources/{src}')).json()['digest']
  r=await o.s.client.post(BASE,json=dict(source_id=src,expected_digest=d,start_date='2026-11-09',end_date='2026-11-15',employee_ids=[o.eid])|patch);assert r.status_code in (404,422)

@pytest.mark.asyncio
async def test_read_permissions_and_corrupt_scope_do_not_lie(week):
 o=week;v,_=await o.save();assert (await o.act(v)).status_code==200
 o.s.set_scope('self')
 assert len(await o.read())==1
 assert (await o.s.client.get(QUERY,params=dict(start_date='2026-11-09',end_date='2026-11-15',employee_id=o.s.people[3].id))).status_code==404
 assert (await o.s.client.get(BASE)).status_code==404
 o.s.set_scope('company');row=await o.s.db.get(ScheduleWeekVersion,v['id']);row.employee_ids=None;await o.s.db.commit()
 assert (await o.assign([(9,o.sid)])).status_code==200
 assert all(r['status']=='needs_review' for r in await o.read())
 r=await o.s.client.get(QUERY,params=dict(start_date='2027-01-01',end_date='2027-01-07'));assert r.status_code==200 and r.json()['items']==[]

@pytest.mark.asyncio
async def test_crossnight_requires_enabled_ownership_and_counts_schedule_day(week):
 o=week;v,_=await o.save();assert (await o.act(v)).status_code==200
 r=await o.s.client.post('/api/v1/attendance/shifts',json=dict(code=o.s.prefix+'night',name='隔离夜班',start_minute=1320,end_minute=360,end_day_offset=1));assert r.status_code in (200,201),r.text
 night=r.json()['id']
 assert (await o.assign([(d,o.rest) for d in range(9,16)]+[])).status_code==200
 assert (await o.assign([(15,night)])).status_code==200
 row=(await o.read())[0];assert row['status']=='needs_review' and row['known_minutes']==0
 # Explicit schedule-day plan via normal service, committed only in isolated fixture.
 from app.services import day_policies,day_policy_rules
 p=dict(day_policy_rules.DEFAULTS,scenario='schedule',method='schedule_day',scope_type='employee',scope_values=[o.eid],name='隔离排班日归属')
 plan=await day_policies.save(o.s.db,plan_id=None,value=p,start=date(2026,11,9),end=date(2026,11,15),actor=1)
 await day_policies.action(o.s.db,version_id=plan.id,kind='enabled',checksum=plan.digest,expected=0,actor=1);await o.s.db.commit()
 row=(await o.read())[0];assert row['status']=='ok' and row['known_minutes']==480 and row['ownership_refs'][0]['date']=='2026-11-15'

@pytest.mark.asyncio
async def test_week_limit_rejects_whole_batch_cycle_and_longer_shared_shift(week):
    o = week
    version, _ = await o.save(8, limit_action='block')
    assert (await o.act(version)).json()['limit_action'] == 'block'
    assert (await o.assign([(9,o.sid)])).status_code == 200
    rejected = await o.assign([(10,o.sid),(11,o.rest)])
    assert rejected.status_code == 409 and rejected.json()['code'] == 'SCHEDULE_HOURS_LIMIT'
    # 旧夹具跨请求共用会话，按默认请求会话的异常处理回滚。
    await o.s.db.rollback()
    assert (await o.read())[0]['known_minutes'] == 480
    result = await o.s.client.post('/api/v1/attendance/schedule/cycle', json={
        'employee_ids':[o.eid], 'anchor_date':'2026-11-10','end_date':'2026-11-12','pattern':[o.sid]})
    assert result.status_code == 409 and result.json()['code'] == 'SCHEDULE_HOURS_LIMIT'
    await o.s.db.rollback()
    assert (await o.read())[0]['known_minutes'] == 480
    longer = await o.s.client.put(f'/api/v1/attendance/shifts/{o.sid}', json={
        'code':o.s.prefix+'day', 'name':'延长班次', 'start_minute':540,'end_minute':1080})
    assert longer.status_code == 409 and longer.json()['code'] == 'SCHEDULE_HOURS_LIMIT'
    await o.s.db.rollback()
    assert (await o.read())[0]['known_minutes'] == 480
