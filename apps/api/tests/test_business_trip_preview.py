"""申报出差连续区间的覆盖预览；真实隔离库，不写实际考勤。"""
import json
from copy import deepcopy
from datetime import date
from dataclasses import replace
import pytest,pytest_asyncio
from sqlalchemy import select,delete
from app.models.attendance import OutingRule,AttendanceShift,ShiftSchedule,HolidayCalendar,AttendanceSpecial,LeaveRecord,DailyAttendance,PunchRecord,AttendanceChange,AttendanceMonthSummary
from app.models.approval import FlowInstance,FlowActionLog,FlowNodeInstance,PublicOutingApprovalEffect,ApprovalBusinessEffect
from app.models.public_outing_version import PublicOutingRuleVersion
from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
from app.models.payroll import PayrollTask,PayrollDetail
from app.services import public_outing_versions as rules
from app.services.day_policy_rules import DEFAULTS
from app.services.request_contract import payload_hash
from app.main import app
from app.api.deps import get_current_principal
from tests.test_public_outing_preview import preview_sample
from tests.test_public_outing_completion import public
from tests.test_approval_completion import completion,act
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample
BASE='/api/v1/attendance/public-outing-rule-versions'

@pytest_asyncio.fixture
async def trip_sample(preview_sample):
 s=preview_sample
 src=OutingRule(name=s.prefix+'出差核对',kind='trip',scope_type='all',status='active',min_minutes=300,step_minutes=30,max_minutes=60,punch_required=True,count_rest_days=True);s.db.add(src);await s.db.flush()
 v,_=await rules.save(s.db,src.id,rules.digest(rules.snapshot(src)),[s.people[0].id,s.people[1].id],date(2026,11,1),date(2026,12,2),s.actor)
 await s.db.commit();await s.db.refresh(v)
 r=await s.client.post('/api/v1/attendance/settings/day-policies',json=dict(DEFAULTS,name='出差排班日草稿',scenario='business_trip',method='schedule_day',scope_type='employee',scope_values=[s.people[0].id,s.people[1].id],effective_from='2026-11-01',effective_to='2026-12-02'));assert r.status_code==201,r.text;plan=r.json()
 shift=await s.db.scalar(select(AttendanceShift).where(AttendanceShift.code==s.prefix+'shift'))
 for d in [date(2026,11,29),date(2026,11,30),date(2026,12,1),date(2026,12,2)]:s.db.add(ShiftSchedule(employee_id=s.people[0].id,work_date=d,shift_id=shift.id))
 await s.db.commit()
 s.trip_version=v;s.trip_source=src;s.trip_plan=plan
 s.tbody=dict(rule_version_id=v.id,expected_rule_digest=v.digest,day_version_id=plan['id'],expected_day_digest=plan['digest'],employee_ids=[s.people[0].id],start_date='2026-11-02',end_date='2026-11-03')
 async def run(**kw):return await s.client.post(BASE+'/trip-preview',json=s.tbody|kw)
 async def approved(**kw):return await s.approved('business_trip',**dict(time_mode='specified',start_date='2026-11-02',end_date='2026-11-03',start_time='10:00',end_time='15:00')|kw)
 s.tpreview=run;s.trip=approved;yield s

def result(r):assert r.status_code==200,r.text;return r.json()

async def data(db):
 models=[OutingRule,PublicOutingRuleVersion,FlowInstance,FlowActionLog,FlowNodeInstance,PublicOutingApprovalEffect,ApprovalBusinessEffect,AttendanceSpecial,LeaveRecord,DailyAttendance,PunchRecord,AttendanceChange,AttendanceMonthSummary,AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent,PayrollTask,PayrollDetail,ShiftSchedule,AttendanceShift]
 return json.dumps({m.__tablename__:[dict(x) for x in (await db.execute(select(m.__table__).order_by(*m.__table__.primary_key.columns))).mappings()] for m in models},default=str,sort_keys=True)

@pytest.mark.asyncio
async def test_continuous_merge_leave_and_no_business_writes(trip_sample):
 s=trip_sample;await s.trip();await s.trip(start_time='11:00',end_time='14:00');await s.approved('leave',start_date='2026-11-03',end_date='2026-11-03',start_time='14:00',end_time='15:00',days='.125')
 before=await data(s.db);r=result(await s.tpreview());assert [d['candidate_minutes'] for d in r['items'][0]['days']]==[420,240]
 assert r['items'][0]['total_minutes']==660 and r['items'][0]['days'][1]['deducted_leave_minutes']==60
 assert r['source_settings']['min_minutes']==300 and r['source_settings']['max_minutes']==60
 assert r['business_type']=='business_trip' and r['rule_version']['id']==s.trip_version.id and '仅汇总本次选择' in r['message']
 again=result(await s.tpreview());assert again['input_digest']==r['input_digest'] and await data(s.db)==before
 old=result(await s.preview());assert old['items'][0]['total_minutes'] is None  # 原外出入口仍不计算出差。

@pytest.mark.asyncio
@pytest.mark.parametrize('start,end,last,expected',[('10:00','00:00','2026-11-03',[420,0]),('22:00','02:00','2026-11-03',[0,0]),('10:00','11:00','2026-11-02',[60,0])])
async def test_midnight_outside_work_and_same_day(trip_sample,start,end,last,expected):
 s=trip_sample;await s.trip(start_time=start,end_time=end,end_date=last);r=result(await s.tpreview());assert [d['candidate_minutes'] for d in r['items'][0]['days']]==expected
 assert r['items'][0]['total_minutes']==sum(expected)

@pytest.mark.asyncio
async def test_window_subset_cross_month_and_multiple_people(trip_sample):
 s=trip_sample;await s.trip();r=result(await s.tpreview(start_date='2026-11-03'));assert r['items'][0]['total_minutes']==300
 await s.trip(start_date='2026-11-30',end_date='2026-12-01');r=result(await s.tpreview(start_date='2026-11-30',end_date='2026-12-01',employee_ids=[s.people[0].id,s.people[1].id]))
 assert r['items'][0]['total_minutes']==720 and r['items'][1]['total_minutes'] is None

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['missing_schedule','neighbor','overlap','night','rest','holiday','weekend','source','receipt','missing_record','bad_leave','bad_cancel'])
async def test_unconfirmed_not_zero(trip_sample,bad):
 s=trip_sample;iid=await s.trip(start_date='2026-11-06',end_date='2026-11-07') if bad=='weekend' else await s.trip()
 row=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid));shift=await s.db.scalar(select(AttendanceShift).where(AttendanceShift.code==s.prefix+'shift'))
 if bad=='missing_schedule':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==date(2026,11,2)))
 elif bad=='neighbor':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==date(2026,11,1)))
 elif bad=='overlap':
  ns=AttendanceShift(code=s.prefix+'night-neighbor',name='合成相邻重叠班',start_minute=1320,end_minute=660,end_day_offset=1,status='active');s.db.add(ns);await s.db.flush();ss=await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==date(2026,11,1)));ss.shift_id=ns.id
 elif bad=='night':shift.start_minute=1320;shift.end_minute=360;shift.end_day_offset=1;shift.break_start_minute=shift.break_end_minute=None
 elif bad=='rest':shift.shift_kind='rest';shift.start_minute=shift.end_minute=0;shift.break_start_minute=shift.break_end_minute=None
 elif bad=='holiday':s.db.add(HolidayCalendar(holiday_date=date(2026,11,2),kind='holiday',year=2026))
 elif bad=='source':row.end_minute=960
 elif bad in ['receipt','missing_record']:
  await s.db.execute(delete(PublicOutingApprovalEffect))
  if bad=='missing_record':await s.db.delete(row)
 elif bad=='bad_leave':s.db.add(LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=date(2026,11,2),end_date=date(2026,11,2),start_minute=600,end_minute=660,leave_days='.125',status='approved'))
 elif bad=='bad_cancel':
  r=await s.client.post(f'/api/v1/attendance/public-outing-records/{row.id}/cancel',json={'reason':'合成取消'});assert r.status_code==200
  e=await s.db.get(PublicOutingApprovalEffect,iid);e.cancel_reason=None
 await s.db.commit();r=result(await s.tpreview(**(dict(start_date='2026-11-06',end_date='2026-11-07') if bad=='weekend' else {})))
 assert r['items'][0]['total_minutes'] is None and any(d['issues'] for d in r['items'][0]['days'])

@pytest.mark.asyncio
async def test_outing_overlap_pending_and_cancel_release(trip_sample):
 s=trip_sample;await s.trip();iid=await s.approved('outing',start_time='10:00',end_time='11:00')
 r=result(await s.tpreview());assert r['items'][0]['total_minutes'] is None and any('外出重叠' in i for i in r['items'][0]['days'][0]['issues'])
 row=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid));assert (await s.client.post(f'/api/v1/attendance/public-outing-records/{row.id}/cancel',json={'reason':'合成取消外出'})).status_code==200
 assert result(await s.tpreview())['items'][0]['total_minutes']==720

@pytest.mark.asyncio
async def test_legacy_date_only_not_1440_and_verified_cancel_excluded(trip_sample):
 s=trip_sample;r,b=await s.create_public('business_trip');assert r.status_code==201;iid=r.json()['instance_id'];inst=await s.db.get(FlowInstance,iid)
 form=deepcopy(inst.form_snapshot)
 for k in ['time_mode','start_time','end_time']:form.pop(k)
 detail={k:form[k] for k in ['destination','start_date','end_date']};form['_request']['payload_hash']=payload_hash('business_trip',b['title'],detail,s.people[0].id);inst.form_snapshot=form;await s.db.commit()
 assert (await act(s,iid)).status_code==200
 assert result(await s.tpreview())['items'][0]['total_minutes'] is None
 row=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid));assert (await s.client.post(f'/api/v1/attendance/public-outing-records/{row.id}/cancel',json={'reason':'合成旧单取消'})).status_code==200
 assert result(await s.tpreview())['items'][0]['total_minutes']==0

@pytest.mark.asyncio
@pytest.mark.parametrize('patch',[{'rule_version_id':9999999},{'expected_rule_digest':'0'*64},{'employee_ids':[]},{'employee_ids':[True]},{'employee_ids':[99999999]},{'start_date':'2026-10-31'},{'end_date':'2026-12-03'},{'day_version_id':9999999},{'expected_day_digest':'0'*64},{'source_id':1}])
async def test_invalid_wholly_rejected(trip_sample,patch):
 r=await trip_sample.tpreview(**patch);assert r.status_code==422 and 'items' not in r.json(),r.text

@pytest.mark.asyncio
async def test_wrong_kind_scope_source_change_and_recovery(trip_sample):
 s=trip_sample;await s.trip()
 r=await s.tpreview(day_version_id=s.preview_body['version_id'],expected_day_digest=s.preview_body['expected_digest']);assert r.status_code==422
 r=await s.client.post(BASE+'/preview',json=s.tbody);assert r.status_code==422
 for ids in [[s.people[0].id]*2,[s.people[2].id]]:assert (await s.tpreview(employee_ids=ids)).status_code==422
 s.trip_source.min_minutes=90;await s.db.commit();assert (await s.tpreview()).status_code==422
 v,_=await rules.save(s.db,s.trip_source.id,rules.digest(rules.snapshot(s.trip_source)),[s.people[0].id],date(2026,11,1),date(2026,12,2),s.actor);await s.db.commit()
 r=result(await s.tpreview(rule_version_id=v.id,expected_rule_digest=v.digest));assert r['items'][0]['total_minutes']==720 and r['source_settings']['min_minutes']==90
 assert s.trip_version.snapshot['min_minutes']==300

@pytest.mark.asyncio
async def test_employee_cannot_preview(trip_sample):
 s=trip_sample;p=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(p,is_super=False,permission_codes=frozenset({'portal:access'}),scopes=(('self',frozenset()),))
 assert (await s.tpreview()).status_code==403

@pytest.mark.asyncio
async def test_nonoverlapping_outing_and_wrong_attribution_method(trip_sample):
 s=trip_sample;await s.trip(end_date='2026-11-02',end_time='11:00');await s.approved('outing',start_time='17:00',end_time='18:00')
 assert result(await s.tpreview())['items'][0]['total_minutes']==60
 p=await s.db.get(AttendanceDayVersion,s.trip_plan['id']);p.snapshot=dict(p.snapshot,method='natural_split');p.digest=rules.digest(p.snapshot);await s.db.commit()
 assert (await s.tpreview(expected_day_digest=p.digest)).status_code==422
