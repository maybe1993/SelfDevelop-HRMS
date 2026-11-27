"""只读公出预览：真实隔离数据库，不把候选分钟当出勤或工资。"""
from copy import deepcopy
from datetime import date
from dataclasses import replace
import pytest,pytest_asyncio
from sqlalchemy import select,func,delete
from app.models.attendance import AttendanceShift,ShiftSchedule,AttendanceSpecial,OutingRule,LeaveRecord,DailyAttendance,PunchRecord,AttendanceChange,HolidayCalendar,LeaveType
from app.models.approval import FlowInstance,PublicOutingApprovalEffect,ApprovalBusinessEffect
from app.models.day_policy import AttendanceDayEvent,AttendanceDayVersion
from app.services.public_outing_preview import candidate
from app.services.day_policy_rules import DEFAULTS
from app.api.deps import get_current_principal
from app.main import app
from tests.test_public_outing_completion import public
from tests.test_approval_completion import completion,act
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample

@pytest_asyncio.fixture
async def preview_sample(public):
 s=public;eid=s.people[0].id
 lt=await s.db.scalar(select(LeaveType).where(LeaveType.key=='personal'));lt.min_unit='hour';lt.allow_half_day=True;await s.db.flush()
 r=await s.client.post('/api/v1/attendance/settings/day-policies',json=dict(DEFAULTS,name='外出预览方案',scenario='outing',method='schedule_day',scope_type='employee',scope_values=[eid],effective_from='2026-11-01',effective_to='2026-11-30'));assert r.status_code==201,r.text
 plan=r.json()
 source=OutingRule(name=s.prefix+'外出',kind='outing',scope_type='employee',scope_values='['+str(eid)+']',status='active',min_minutes=300,step_minutes=30,max_minutes=60,punch_required=True,count_rest_days=True);s.db.add(source);await s.db.flush()
 s.preview_body=dict(source_id=source.id,version_id=plan['id'],expected_digest=plan['digest'],employee_ids=[eid],start_date='2026-11-02',end_date='2026-11-02')
 async def run(**changes):return await s.client.post('/api/v1/attendance/settings/public-outing-preview',json=s.preview_body|changes)
 async def approved(kind='outing',**patch):
  original=s.body
  def body(k='leave',**kw):
   b=original(k,**kw)
   if k=='outing':b['detail'].update(start_time='10:00',end_time='15:00')
   b['detail'].update(patch);return b
  s.body=body
  try:r,_=await s.create_public(kind) if kind!='leave' else await s.create()
  finally:s.body=original
  assert r.status_code==201,r.text;iid=r.json()['instance_id'];r=await act(s,iid);assert r.status_code==200,r.text;return iid
 s.preview=run;s.approved=approved
 yield s

def day(r):assert r.status_code==200,r.text;return r.json()['items'][0]['days'][0]

@pytest.mark.asyncio
async def test_merge_break_leave_cancel_and_no_writes(preview_sample):
 s=preview_sample;ids=[await s.approved(),await s.approved(start_time='11:00',end_time='14:00')]
 capability=await s.client.get('/api/v1/attendance/settings/capabilities');assert capability.status_code==200
 caption=next(x for x in capability.json()['items'] if x['key']=='outing')['label'];assert caption=='来源、预览与公出单列分钟已接入' and '参与计算' not in caption
 before=await s.db.scalar(select(func.count(AttendanceChange.id)));counts=[await s.db.scalar(select(func.count()).select_from(m)) for m in (DailyAttendance,PunchRecord,AttendanceDayEvent)]
 r=await s.preview();d=day(r);assert d['candidate_minutes']==240 and d['covered_minutes']==240 and d['deducted_leave_minutes']==0
 first=r.json()['input_digest'];assert (await s.preview()).json()['input_digest']==first
 await s.approved('leave',start_time='14:00',end_time='15:00',days='0.125')
 r=await s.preview();d=day(r);assert d['candidate_minutes']==180 and d['deducted_leave_minutes']==60;assert r.json()['input_digest']!=first
 leave=await s.db.scalar(select(LeaveRecord));leave.status='cancelled';await s.db.flush();assert day(await s.preview())['candidate_minutes']==240
 rec=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==ids[0]));r=await s.client.post(f'/api/v1/attendance/public-outing-records/{rec.id}/cancel',json={'reason':'仅核对预览'});assert r.status_code==200
 d=day(await s.preview());assert d['candidate_minutes']==120 and any(x['status']=='cancelled' for x in d['sources'])
 assert [await s.db.scalar(select(func.count()).select_from(m)) for m in (DailyAttendance,PunchRecord,AttendanceDayEvent)]==counts
 # 请假自身批准产生既有变更；预览本身不再写任何记录。
 n=await s.db.scalar(select(func.count(AttendanceChange.id)));assert n>=before
 await s.preview();assert await s.db.scalar(select(func.count(AttendanceChange.id)))==n

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['trip','missing_schedule','missing_neighbor','night','rest','holiday','bad_source','old_source','missing_record','old_leave','bad_leave','outside_plan','outside_source','overlap','bad_leave_receipt','missing_bad_owner','incomplete_cancel'])
async def test_unconfirmed_is_null_not_zero(preview_sample,bad):
 s=preview_sample;eid=s.people[0].id;iid=await s.approved('business_trip' if bad=='trip' else 'outing')
 row=await s.db.scalar(select(AttendanceSpecial));shift=await s.db.scalar(select(AttendanceShift).where(AttendanceShift.code==s.prefix+'shift'))
 if bad=='missing_schedule':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==eid,ShiftSchedule.work_date==date(2026,11,2)))
 elif bad=='missing_neighbor':await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==eid,ShiftSchedule.work_date==date(2026,11,1)))
 elif bad=='night':shift.start_minute=1320;shift.end_minute=360;shift.break_start_minute=None;shift.break_end_minute=None;shift.end_day_offset=1
 elif bad=='rest':shift.shift_kind='rest';shift.start_minute=shift.end_minute=0;shift.break_start_minute=None;shift.break_end_minute=None
 elif bad=='holiday':s.db.add(HolidayCalendar(holiday_date=date(2026,11,2),kind='holiday',year=2026))
 elif bad=='bad_source':row.end_minute=1000
 elif bad=='old_source':await s.db.execute(delete(PublicOutingApprovalEffect))
 elif bad=='missing_record':await s.db.execute(delete(PublicOutingApprovalEffect));await s.db.delete(row)
 elif bad=='old_leave':s.db.add(LeaveRecord(employee_id=eid,leave_type='personal',start_date=date(2026,11,2),end_date=date(2026,11,2),start_minute=840,end_minute=900,leave_days='.125',status='approved'))
 elif bad=='bad_leave':
  await s.approved('leave',start_time='14:00',end_time='15:00',days='.125');lr=await s.db.scalar(select(LeaveRecord));lr.end_minute=960
 elif bad=='bad_leave_receipt':
  await s.approved('leave',start_time='14:00',end_time='15:00',days='.125');effect=await s.db.scalar(select(ApprovalBusinessEffect));effect.instance_id=iid
 elif bad=='missing_bad_owner':
  await s.db.execute(delete(PublicOutingApprovalEffect));await s.db.delete(row);inst=await s.db.get(FlowInstance,iid);form=deepcopy(inst.form_snapshot);form['applicant_employee_id']=s.people[1].id;form['_request']['owner_employee_id']=s.people[1].id;inst.form_snapshot=form
 elif bad=='incomplete_cancel':
  r=await s.client.post(f'/api/v1/attendance/public-outing-records/{row.id}/cancel',json={'reason':'取消后检查坏生效记录'});assert r.status_code==200;effect=await s.db.scalar(select(PublicOutingApprovalEffect));effect.cancel_reason=None
 elif bad=='outside_plan':p=await s.db.get(AttendanceDayVersion,s.preview_body['version_id']);p.effective_to=date(2026,11,1)
 elif bad=='outside_source':source=await s.db.get(OutingRule,s.preview_body['source_id']);source.scope_values='['+str(s.people[1].id)+']'
 elif bad=='overlap':
  night=AttendanceShift(code=s.prefix+'neighbor',name='相邻夜班',start_minute=1320,end_minute=660,end_day_offset=1,status='active');s.db.add(night);await s.db.flush()
  ss=await s.db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id==eid,ShiftSchedule.work_date==date(2026,11,1)));ss.shift_id=night.id
 await s.db.flush();d=day(await s.preview());assert d['status']=='needs_review' and d['candidate_minutes'] is None and d['issues'];assert (await s.preview()).json()['items'][0]['total_minutes'] is None

@pytest.mark.asyncio
async def test_zero_and_multi_employee_independence(preview_sample):
 s=preview_sample;await s.approved(start_time='12:00',end_time='13:00');d=day(await s.preview());assert d['status']=='ready' and d['candidate_minutes']==0
 r=await s.preview(employee_ids=[s.people[0].id,s.people[1].id]);assert r.status_code==200
 assert r.json()['items'][0]['total_minutes']==0 and r.json()['items'][1]['total_minutes'] is None

@pytest.mark.asyncio
@pytest.mark.parametrize('change',[{'end_date':'2026-12-05'},{'employee_ids':[]},{'employee_ids':[True]},{'expected_digest':'0'*64},{'version_id':9999999},{'employee_ids':[99999999]}])
async def test_invalid_input_refused(preview_sample,change):
 r=await preview_sample.preview(**change);assert r.status_code in (404,422),r.text

@pytest.mark.asyncio
async def test_employee_cannot_access_preview(preview_sample):
 s=preview_sample;principal=app.dependency_overrides[get_current_principal]();app.dependency_overrides[get_current_principal]=lambda:replace(principal,is_super=False,permission_codes=frozenset({'portal:access'}),scopes=(('self',frozenset()),))
 assert (await s.preview()).status_code==403

@pytest.mark.parametrize('work,requests,leaves,total',[([[540,720],[780,1080]],[[600,900]],[],240),([[540,720],[780,1080]],[[600,900],[660,840]],[[840,900]],180),([[540,720],[780,1080]],[[720,780]],[],0)])
def test_raw_minutes_no_rounding(work,requests,leaves,total):assert candidate(work,requests,leaves)[2]==total

@pytest.mark.asyncio
async def test_enabled_calendar_is_pending_until_separately_supported(preview_sample):
 from app.models.attendance import ScheduleCompliance,WorkCalendar
 from app.models.schedule_calendar import ScheduleCalendarVersion,ScheduleCalendarEvent
 s=preview_sample;await s.approved()
 compliance=ScheduleCompliance(name=s.prefix+'合规',status='active');calendar=WorkCalendar(name=s.prefix+'日历',rest_kind='weekly',rest_weekdays='5,6')
 s.db.add_all([compliance,calendar]);await s.db.flush()
 version=ScheduleCalendarVersion(source_id=compliance.id,calendar_id=calendar.id,version=1,start_date=date(2026,11,2),end_date=date(2026,11,2),employee_ids=[s.people[0].id],snapshot={},digest='a'*64,created_by=s.actor);s.db.add(version);await s.db.flush()
 event=ScheduleCalendarEvent(version_id=version.id,action='enabled',actor_id=s.actor,reason='核对日历口径');s.db.add(event);await s.db.flush()
 d=day(await s.preview());assert d['candidate_minutes'] is None and any('日历' in x for x in d['issues'])
 event.action='stopped';await s.db.flush();assert day(await s.preview())['candidate_minutes']==240
