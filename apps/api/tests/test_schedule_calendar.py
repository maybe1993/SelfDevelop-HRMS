"""日历限制真实 PostgreSQL 隔离验证，不改正式资料。"""
import json
from datetime import date
from types import SimpleNamespace as NS
import pytest
import pytest_asyncio
from sqlalchemy import select
from app.models.attendance import ShiftSchedule,AttendanceShift,WorkCalendar,HolidayCalendar
from app.models.schedule_calendar import ScheduleCalendarVersion,ScheduleCalendarEvent
from app.services import schedule_calendar_rules as rules
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
BASE='/api/v1/attendance/settings/calendar-restriction-versions'


def cal(**values):
    return NS(id=4,**(dict(rest_kind='weekly',rest_weekdays='5,6',rest_month_days=None,special_dates='[]')|values))


def test_calendar_priority_and_explicit_workday_override():
    c=cal(special_dates=json.dumps([dict(date='2026-11-14',to_rest=False),dict(date='2026-11-15',to_rest=True)]))
    holidays=[NS(id=1,holiday_date=date(2026,11,14),kind='holiday',year=2026),NS(id=2,holiday_date=date(2026,11,15),kind='workday',year=2026)]
    rows=rules.capture(c,holidays,date(2026,11,13),date(2026,11,16))['days']
    assert [(r['kind'],r['source']) for r in rows]==[('work','weekly'),('holiday','maintained'),('work','maintained'),('work','weekly')]
    assert rules.capture(c,[],date(2026,11,14),date(2026,11,15))['days'][0]['kind']=='work'


@pytest.mark.parametrize('values',[
    dict(rest_kind='wrong'),dict(rest_weekdays=''),dict(rest_weekdays='6,6'),dict(rest_weekdays='7'),
    dict(rest_weekdays='５'),dict(special_dates='{}'),dict(special_dates='bad'),
    dict(special_dates='[{"date":"2026-11-14","to_rest":1}]'),
    dict(special_dates='[{"date":"2026-11-14","to_rest":true},{"date":"2026-11-14","to_rest":false}]'),
])
def test_bad_calendar_inputs_are_not_silently_assumed(values):
    with pytest.raises(ValueError):rules.capture(cal(**values),[],date(2026,11,14),date(2026,11,15))


def test_monthly_short_month_leap_and_unrelated_special():
    c=cal(rest_kind='monthly',rest_month_days='29,31',special_dates='[{"date":"2020-01-01","to_rest":1}]')
    assert rules.capture(c,[],date(2024,2,28),date(2024,3,1))['days'][1]['kind']=='rest'
    assert len(rules.capture(c,[],date(2026,2,28),date(2026,3,1))['days'])==2
    assert rules.capture(cal(rest_kind='none'),[],date(2026,11,14),date(2026,11,14))['days'][0]['kind']=='work'
    assert rules.dates(date.max,date.max)==[date.max]
    with pytest.raises(ValueError):rules.dates(date(2026,1,1),date(2027,1,8))


@pytest_asyncio.fixture
async def calendar(expanded):
    s=expanded;s.set_scope('company');eid=s.people[0].id
    r=await s.client.post('/api/v1/attendance/settings/calendars',json=dict(name=s.prefix+'日历',rest_kind='weekly',rest_weekdays='5,6'))
    assert r.status_code==201,r.text
    cid=r.json()['id']
    r=await s.client.post('/api/v1/attendance/settings/compliances',json=dict(name=s.prefix+'限制',rest_day_no_rest_shift=True,holiday_no_rest_shift=True))
    assert r.status_code==201,r.text
    source=r.json()['id']
    r=await s.client.post('/api/v1/attendance/shifts',json=dict(code=s.prefix+'R',name='隔离休息班',shift_kind='rest',start_minute=0,end_minute=0))
    assert r.status_code in (200,201),r.text
    rest=r.json()['id']
    body=dict(source_id=source,calendar_id=cid,employee_ids=[eid],start_date='2026-11-13',end_date='2026-11-16')
    async def save(**changes):
        value=body|changes
        p=await s.client.post(BASE+'/preview',json=value);assert p.status_code==200,p.text
        r=await s.client.post(BASE,json=value|dict(expected_source_digest=p.json()['source_digest'],expected_basis_digest=p.json()['basis_digest']))
        assert r.status_code==201,r.text
        return r.json()
    async def act(v,action='enabled'):
        return await s.client.post(f"{BASE}/{v['id']}/action",json=dict(expected_event_id=v['event_id'],action=action,reason='隔离核对'))
    async def assign(items):
        return await s.client.post('/api/v1/attendance/schedule/assign',json=dict(items=[dict(employee_id=e,work_date=d,shift_id=sh) for e,d,sh in items]))
    async def current():
        return {(r.employee_id,str(r.work_date)):r.shift_id for r in (await s.db.scalars(select(ShiftSchedule).execution_options(populate_existing=True))).all()}
    yield NS(s=s,eid=eid,other=s.people[3].id,cid=cid,source=source,rest=rest,work=s.shift.id,body=body,save=save,act=act,assign=assign,current=current)


def blocked(r):
    assert r.status_code==409 and r.json()['code']=='SCHEDULE_CALENDAR_RESTRICTION',r.text


@pytest.mark.asyncio
async def test_preview_save_no_enable_and_existing_conflict(calendar):
    o=calendar
    p=await o.s.client.post(BASE+'/preview',json=o.body);assert p.status_code==200,p.text
    assert len(p.json()['days'])==4 and p.json()['days'][1]['restricted'] is True
    assert not (await o.s.db.scalars(select(ScheduleCalendarVersion))).all()
    v=await o.save()
    assert not (await o.s.db.scalars(select(ScheduleCalendarEvent))).all()
    assert (await o.assign([(o.eid,'2026-11-14',o.work)])).status_code==200
    blocked(await o.act(v))
    assert (await o.assign([(o.eid,'2026-11-14',o.rest)])).status_code==200
    assert (await o.act(v)).status_code==200


@pytest.mark.asyncio
async def test_manual_and_cycle_reject_entire_batch_rest_allowed(calendar):
    o=calendar;v=await o.save();assert (await o.act(v)).status_code==200
    before=await o.current()
    blocked(await o.assign([(o.other,'2026-11-14',o.work),(o.eid,'2026-11-13',o.work),(o.eid,'2026-11-14',o.work)]))
    assert await o.current()==before
    r=await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],anchor_date='2026-11-13',end_date='2026-11-16',pattern=[o.work]))
    blocked(r);assert await o.current()==before
    assert (await o.assign([(o.eid,'2026-11-13',o.work),(o.eid,'2026-11-14',o.rest),(o.other,'2026-11-14',o.work)])).status_code==200
    r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-11-14',end_date='2026-11-14'))
    assert r.status_code==200,r.text


@pytest.mark.asyncio
async def test_basis_change_requires_review_but_stop_recovers(calendar):
    o=calendar;v=(await o.act(await o.save())).json()
    assert (await o.assign([(o.eid,'2026-11-14',o.rest)])).status_code==200
    before=await o.current()
    row=await o.s.db.get(WorkCalendar,o.cid);row.special_dates='[{"date":"2026-11-13","to_rest":true}]';await o.s.db.commit()
    blocked(await o.assign([(o.eid,'2026-11-14',o.rest)]));assert await o.current()==before
    r=await o.s.client.get(BASE);assert r.json()[0]['basis_issue'] and not r.json()[0]['data_issue']
    r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-11-14',end_date='2026-11-14'));blocked(r)
    blocked(await o.act(v))
    stopped=await o.act(v,'stopped');assert stopped.status_code==200,stopped.text
    assert (await o.assign([(o.eid,'2026-11-14',o.work)])).status_code==200


@pytest.mark.asyncio
async def test_unrelated_inputs_and_calendar_rename_do_not_block(calendar):
    o=calendar;v=await o.save();assert (await o.act(v)).status_code==200
    row=await o.s.db.get(WorkCalendar,o.cid);row.name+='改名';row.special_dates='[{"date":"2026-12-01","to_rest":true}]'
    o.s.db.add(HolidayCalendar(holiday_date=date(2027,1,1),kind='holiday',year=2027));await o.s.db.commit()
    assert (await o.assign([(o.eid,'2026-11-14',o.rest)])).status_code==200
    assert not (await o.s.client.get(BASE)).json()[0]['basis_issue']


@pytest.mark.asyncio
async def test_stale_preview_empty_scope_and_conflict_event_protection(calendar):
    o=calendar
    assert (await o.s.client.post(BASE+'/preview',json=o.body|dict(employee_ids=[]))).status_code==422
    p=(await o.s.client.post(BASE+'/preview',json=o.body)).json()
    c=await o.s.db.get(WorkCalendar,o.cid);c.rest_weekdays='6';await o.s.db.commit()
    r=await o.s.client.post(BASE,json=o.body|dict(expected_source_digest=p['source_digest'],expected_basis_digest=p['basis_digest']))
    assert r.status_code==409,r.text
    v=await o.save();enabled=(await o.act(v)).json()
    other=await o.save();assert (await o.act(other)).status_code==409
    assert (await o.act(v,'stopped')).status_code==409
    assert len((await o.s.db.scalars(select(ScheduleCalendarEvent))).all())==1
    assert (await o.act(enabled,'stopped')).status_code==200


@pytest.mark.asyncio
async def test_rest_shift_change_cannot_bypass_and_bad_basis_stops_shared_mutations(calendar):
    o=calendar;v=await o.save();assert (await o.act(v)).status_code==200
    assert (await o.assign([(o.eid,'2026-11-14',o.rest)])).status_code==200
    r=await o.s.client.put(f'/api/v1/attendance/shifts/{o.rest}',json=dict(code=o.s.prefix+'R',name='隔离改工作',shift_kind='fixed',start_minute=540,end_minute=1080));blocked(r)
    rest=await o.s.db.get(AttendanceShift,o.rest,populate_existing=True);assert rest.shift_kind=='rest'
    c=await o.s.db.get(WorkCalendar,o.cid);c.rest_weekdays='0';await o.s.db.commit()
    blocked(await o.s.client.delete(f'/api/v1/attendance/shifts/{o.rest}'))
    blocked(await o.s.client.post(f'/api/v1/attendance/shifts/{o.rest}/enable',json={}))
    assert (await o.s.db.get(AttendanceShift,o.rest,populate_existing=True)).status=='active'


@pytest.mark.asyncio
async def test_bad_scope_blocks_relevant_dates_only(calendar):
    o=calendar;v=await o.save();assert (await o.act(v)).status_code==200
    row=await o.s.db.get(ScheduleCalendarVersion,v['id']);row.employee_ids={'bad':True};await o.s.db.commit()
    blocked(await o.assign([(o.eid,'2026-11-14',o.rest)]))
    assert (await o.assign([(o.eid,'2026-12-01',o.work)])).status_code==200


@pytest.mark.asyncio
async def test_crossnight_requires_explicit_schedule_day_and_stopped_plan_blocks(calendar):
    o=calendar;v=await o.save();assert (await o.act(v)).status_code==200
    r=await o.s.client.post('/api/v1/attendance/shifts',json=dict(code=o.s.prefix+'N',name='隔离夜班',start_minute=1320,end_minute=360,end_day_offset=1))
    assert r.status_code in (200,201),r.text
    night=r.json()['id']
    blocked(await o.assign([(o.eid,'2026-11-13',night)]))
    from app.services import day_policies,day_policy_rules
    value=dict(day_policy_rules.DEFAULTS,scenario='schedule',method='schedule_day',scope_type='employee',scope_values=[o.eid],name='隔离排班归属')
    plan=await day_policies.save(o.s.db,plan_id=None,value=value,start=date(2026,11,13),end=date(2026,11,16),actor=1)
    _,event,_=await day_policies.action(o.s.db,version_id=plan.id,kind='enabled',checksum=plan.digest,expected=0,actor=1);await o.s.db.commit()
    plan_id,checksum,event_id=plan.id,plan.digest,event.id
    # 周五夜班越过周六，但按明确排班日检查；周六开始的夜班仍拒绝。
    assert (await o.assign([(o.eid,'2026-11-13',night)])).status_code==200
    blocked(await o.assign([(o.eid,'2026-11-14',night)]))
    await day_policies.action(o.s.db,version_id=plan_id,kind='stopped',checksum=checksum,expected=event_id,actor=1);await o.s.db.commit()
    blocked(await o.assign([(o.eid,'2026-11-13',night)]))


@pytest.mark.asyncio
async def test_maintained_workday_holiday_and_special_priority_in_real_writes(calendar):
    o=calendar
    c=await o.s.db.get(WorkCalendar,o.cid);c.special_dates='[{"date":"2026-11-13","to_rest":false},{"date":"2026-11-14","to_rest":true}]'
    o.s.db.add_all([HolidayCalendar(holiday_date=date(2026,11,13),kind='holiday',year=2026),HolidayCalendar(holiday_date=date(2026,11,14),kind='workday',year=2026)])
    await o.s.db.commit()
    v=await o.save();assert (await o.act(v)).status_code==200
    blocked(await o.assign([(o.eid,'2026-11-13',o.work)]))
    assert (await o.assign([(o.eid,'2026-11-14',o.work),(o.eid,'2026-11-13',o.rest)])).status_code==200


@pytest.mark.asyncio
async def test_manager_required_for_calendar_version_reads_and_writes(calendar):
    o=calendar;o.s.set_scope('self')
    assert (await o.s.client.get(BASE)).status_code==404
    assert (await o.s.client.post(BASE+'/preview',json=o.body)).status_code==404
    o.s.set_scope('company',permissions=frozenset({'attendance:read'}))
    assert (await o.s.client.get(BASE)).status_code==403
