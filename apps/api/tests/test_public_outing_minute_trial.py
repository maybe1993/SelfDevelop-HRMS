"""固定参数独立试算的整数边界和真实数据库只读验证。"""
from datetime import date
from dataclasses import replace
import pytest,pytest_asyncio
from sqlalchemy import select,delete
from app.main import app
from app.api.deps import get_current_principal
from app.models.attendance import OutingRule,ShiftSchedule
from app.services import public_outing_versions as rules
from app.services.public_outing_minute_trial import calculate,parameters,ALGORITHM
from tests.test_business_trip_preview import trip_sample,preview_sample,public,completion,requests_sample,sample,data
from tests.test_public_outing_version_preview import version_preview
BASE='/api/v1/attendance/public-outing-rule-versions'

@pytest.mark.parametrize('raw,minimum,step,maximum,expected',[(59,60,30,None,0),(60,60,30,None,60),(61,60,30,None,60),(109,30,15,100,90),(50,40,30,None,0),(61,None,None,None,61),(61,0,None,0,0),(0,None,None,None,0),(30,30,15,30,30),(29,0,30,None,0),(145,0,30,100,90),(61,0,1,None,61)])
def test_integer_boundaries(raw,minimum,step,maximum,expected):
 r=calculate(raw,dict(min_minutes=minimum,step_minutes=step,max_minutes=maximum));assert r['trial_minutes']==expected and r['reduced_minutes']==raw-expected

@pytest.mark.parametrize('patch',[dict(min_minutes=True),dict(step_minutes=0),dict(step_minutes=1.5),dict(max_minutes=-1),dict(min_minutes=60,max_minutes=45),dict(min_minutes=1,max_minutes=0)])
def test_invalid_parameters_not_silently_normalized(patch):
 with pytest.raises(ValueError):parameters(dict(min_minutes=None,step_minutes=None,max_minutes=None)|patch)

@pytest_asyncio.fixture
async def minute_sample(version_preview):
 s=version_preview;source=await s.db.get(OutingRule,s.version.source_id);source.min_minutes=30;source.step_minutes=15;source.max_minutes=100;await s.db.commit()
 v,_=await rules.save(s.db,source.id,rules.digest(rules.snapshot(source)),[s.people[0].id],date(2026,11,1),date(2026,11,30),s.actor);await s.db.commit()
 s.mbody=s.vbody|dict(business_type='outing',rule_version_id=v.id,expected_rule_digest=v.digest)
 async def run(**kw):return await s.client.post(BASE+'/minute-trial',json=s.mbody|kw)
 s.mpreview=run;s.minute_source=source;yield s

def result(r):assert r.status_code==200,r.text;return r.json()

@pytest.mark.asyncio
async def test_merge_then_leave_then_daily_trial_and_no_writes(minute_sample):
 s=minute_sample;await s.approved();await s.approved(start_time='11:00',end_time='14:00');await s.approved('leave',start_time='14:00',end_time='15:00',days='.125')
 before=await data(s.db);r=result(await s.mpreview());row=r['items'][0];d=row['days'][0]
 assert (row['total_minutes'],row['trial_total_minutes'])==(180,90)
 assert d['deducted_leave_minutes']==60 and d['minute_trial']['after_cap_minutes']==100 and d['minute_trial']['after_step_minutes']==90
 assert r['trial_only'] and r['algorithm']==ALGORITHM and r['business_type']=='outing'
 assert result(await s.mpreview())['input_digest']==r['input_digest'] and await data(s.db)==before
 old=result(await s.client.post(BASE+'/preview',json={k:v for k,v in s.mbody.items() if k!='business_type'}))
 assert old['items'][0]['total_minutes']==180 and 'trial_total_minutes' not in old['items'][0] and 'trial_only' not in old

@pytest.mark.asyncio
async def test_zero_limit_distinct_from_unset(minute_sample):
 s=minute_sample;await s.approved(start_time='10:00',end_time='11:01')
 for maximum,expected in [(None,61),(0,0)]:
  source=s.minute_source;source.min_minutes=None;source.step_minutes=None;source.max_minutes=maximum;await s.db.commit()
  v,_=await rules.save(s.db,source.id,rules.digest(rules.snapshot(source)),[s.people[0].id],date(2026,11,1),date(2026,11,30),s.actor);await s.db.commit()
  r=result(await s.mpreview(rule_version_id=v.id,expected_rule_digest=v.digest));assert r['items'][0]['total_minutes']==61 and r['items'][0]['trial_total_minutes']==expected

@pytest.mark.asyncio
async def test_pending_does_not_become_zero(minute_sample):
 s=minute_sample;await s.approved();await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==date(2026,11,1)));await s.db.commit()
 r=result(await s.mpreview());assert r['items'][0]['total_minutes'] is None and r['items'][0]['trial_total_minutes'] is None and r['items'][0]['days'][0]['minute_trial'] is None

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[dict(business_type='trip'),dict(business_type='business_trip'),dict(employee_ids=[]),dict(expected_rule_digest='0'*64),dict(expected_day_digest='0'*64),dict(employee_ids=[True]),dict(start_date='2026-10-31'),dict(end_date='2026-12-01'),dict(source_id=1)])
async def test_bad_trial_request_rejected(minute_sample,patch):
 r=await minute_sample.mpreview(**patch);assert r.status_code==422 and 'items' not in r.json()

@pytest.mark.asyncio
async def test_source_change_and_conflicting_values_refuse_trial_only(minute_sample):
 s=minute_sample;await s.approved();s.minute_source.min_minutes=110;await s.db.commit();assert (await s.mpreview()).status_code==422
 v,_=await rules.save(s.db,s.minute_source.id,rules.digest(rules.snapshot(s.minute_source)),[s.people[0].id],date(2026,11,1),date(2026,11,30),s.actor);await s.db.commit()
 body=s.mbody|dict(rule_version_id=v.id,expected_rule_digest=v.digest);r=await s.client.post(BASE+'/minute-trial',json=body);assert r.status_code==422 and '最大分钟小于最小分钟' in r.text
 old=await s.client.post(BASE+'/preview',json={k:v for k,v in body.items() if k!='business_type'});assert old.status_code==200 and old.json()['items'][0]['total_minutes']==240

@pytest.mark.asyncio
async def test_trip_daily_caps_window_and_independent_employee(trip_sample):
 s=trip_sample;await s.trip();src=s.trip_source;src.min_minutes=60;src.step_minutes=30;src.max_minutes=360;await s.db.commit()
 v,_=await rules.save(s.db,src.id,rules.digest(rules.snapshot(src)),[s.people[0].id,s.people[1].id],date(2026,11,1),date(2026,12,2),s.actor);await s.db.commit()
 body=s.tbody|dict(business_type='business_trip',rule_version_id=v.id,expected_rule_digest=v.digest,employee_ids=[s.people[0].id,s.people[1].id]);before=await data(s.db)
 r=result(await s.client.post(BASE+'/minute-trial',json=body));assert (r['items'][0]['total_minutes'],r['items'][0]['trial_total_minutes'])==(720,660)
 assert [d['minute_trial']['trial_minutes'] for d in r['items'][0]['days']]==[360,300] and r['items'][1]['trial_total_minutes'] is None
 r=result(await s.client.post(BASE+'/minute-trial',json=body|dict(start_date='2026-11-03')));assert r['items'][0]['trial_total_minutes']==300 and await data(s.db)==before

@pytest.mark.asyncio
async def test_staff_cannot_run_trial(minute_sample):
 s=minute_sample;p=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(p,is_super=False,permission_codes=frozenset({'portal:access'}),scopes=(('self',frozenset()),))
 assert (await s.mpreview()).status_code==403
