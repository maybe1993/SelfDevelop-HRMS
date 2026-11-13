"""休息日可信加班与排班双向保护；仅服务器隔离库。"""
from datetime import date
from types import SimpleNamespace as NS
import pytest,pytest_asyncio
from sqlalchemy import select,func
from app.models.attendance import ScheduleCompliance,WorkCalendar,AttendanceShift,ShiftSchedule,AttendanceSpecial,HolidayCalendar
from app.models.approval import FlowInstance,OvertimeApprovalEffect
from app.models.schedule_calendar import ScheduleCalendarVersion
from app.services.rule_versions import digest
from tests.test_hs01_scope import sample
from tests.test_request_contract import requests_sample
from tests.test_approval_completion import completion,act
from tests.test_overtime_completion import overtime
BASE='/api/v1/attendance/settings/calendar-restriction-versions'


@pytest_asyncio.fixture
async def rule(overtime):
    s=overtime;eid=s.people[0].id
    work=(await s.db.scalar(select(AttendanceShift).where(AttendanceShift.code==s.prefix+'shift'))).id
    r=await s.client.post('/api/v1/attendance/shifts',json=dict(code=s.prefix+'rest',name='隔离休息班',shift_kind='rest',start_minute=0,end_minute=0));assert r.status_code==201,r.text
    rest=r.json()['id']
    r=await s.client.post('/api/v1/attendance/settings/calendars',json=dict(name=s.prefix+'日历',rest_kind='weekly',rest_weekdays='5,6'));assert r.status_code==201,r.text
    cid=r.json()['id']
    r=await s.client.post('/api/v1/attendance/settings/compliances',json=dict(name=s.prefix+'加班限制',ot_day_rest_only=True));assert r.status_code==201,r.text
    sid=r.json()['id'];body=dict(source_id=sid,calendar_id=cid,employee_ids=[eid],start_date='2026-11-01',end_date='2026-11-08')
    async def save():
        p=await s.client.post(BASE+'/preview',json=body);assert p.status_code==200,p.text
        r=await s.client.post(BASE,json=body|dict(expected_source_digest=p.json()['source_digest'],expected_basis_digest=p.json()['basis_digest']));assert r.status_code==201,r.text
        return r.json()
    async def action(v,kind='enabled'):
        return await s.client.post(f"{BASE}/{v['id']}/action",json=dict(action=kind,reason='隔离核对',expected_event_id=v['event_id']))
    async def assign(day,shift):
        return await s.client.post('/api/v1/attendance/schedule/assign',json=dict(items=[dict(employee_id=eid,work_date=day,shift_id=shift)]))
    async def request(day='2026-11-07',nodes=None,**detail):
        await s.db.refresh(s.user)
        r,b=await s.create_ot(nodes=nodes,detail=dict(ot_date=day,ot_kind='restday')|detail);return r
    async def count(model):return await s.db.scalar(select(func.count()).select_from(model))
    yield NS(s=s,eid=eid,work=work,rest=rest,cid=cid,sid=sid,body=body,save=save,action=action,assign=assign,request=request,count=count)


def blocked(r):assert r.status_code==409,r.text


@pytest.mark.asyncio
async def test_pending_does_not_block_schedule_but_final_approval_rolls_back(rule):
    o=rule;v=await o.save();assert (await o.action(v)).status_code==200
    r=await o.request();assert r.status_code==201,r.text;iid=r.json()['instance_id']
    assert (await o.assign('2026-11-07',o.work)).status_code==200
    blocked(await act(o.s,iid))
    inst=await o.s.db.get(FlowInstance,iid);assert inst.status=='pending' and inst.action_count==0
    assert await o.count(AttendanceSpecial)==0 and await o.count(OvertimeApprovalEffect)==0
    assert (await o.assign('2026-11-07',o.rest)).status_code==200
    assert (await act(o.s,iid)).status_code==200
    blocked(await o.assign('2026-11-07',o.work))


@pytest.mark.asyncio
async def test_approved_then_enable_detects_existing_work_cancel_releases(rule):
    o=rule;r=await o.request();iid=r.json()['instance_id'];assert (await act(o.s,iid)).status_code==200
    v=await o.save();blocked(await o.action(v))
    assert (await o.assign('2026-11-07',o.rest)).status_code==200
    assert (await o.action(v)).status_code==200
    effect=await o.s.db.get(OvertimeApprovalEffect,iid);rid=effect.special_record_id
    blocked(await o.assign('2026-11-07',o.work))
    r=await o.s.client.post(f'/api/v1/attendance/overtime-records/{rid}/cancel',json=dict(reason='隔离取消'));assert r.status_code==200,r.text
    assert (await o.assign('2026-11-07',o.work)).status_code==200
    assert (await o.s.db.get(FlowInstance,iid)).status=='approved'


@pytest.mark.asyncio
async def test_workday_and_maintained_workday_are_not_restricted(rule):
    o=rule
    o.s.db.add(HolidayCalendar(holiday_date=date(2026,11,7),kind='workday',year=2026));await o.s.db.commit()
    assert (await o.action(await o.save())).status_code==200
    for day in ['2026-11-06','2026-11-07']:
        r=await o.request(day);assert (await act(o.s,r.json()['instance_id'])).status_code==200
        assert (await o.assign(day,o.work)).status_code==200


@pytest.mark.asyncio
async def test_holiday_overrides_workday_and_missing_schedule_blocks_approval(rule):
    o=rule;o.s.db.add(HolidayCalendar(holiday_date=date(2026,11,6),kind='holiday',year=2026));await o.s.db.commit()
    assert (await o.action(await o.save())).status_code==200
    r=await o.request('2026-11-06');iid=r.json()['instance_id'];blocked(await act(o.s,iid))
    r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-11-06',end_date='2026-11-06'));assert r.status_code==200,r.text
    blocked(await act(o.s,iid))
    assert (await o.assign('2026-11-06',o.rest)).status_code==200
    assert (await act(o.s,iid)).status_code==200


@pytest.mark.asyncio
async def test_cycle_and_shared_rest_shift_change_cannot_bypass(rule):
    o=rule;assert (await o.assign('2026-11-07',o.rest)).status_code==200
    assert (await o.action(await o.save())).status_code==200
    r=await o.request();assert (await act(o.s,r.json()['instance_id'])).status_code==200
    r=await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],anchor_date='2026-11-06',end_date='2026-11-07',pattern=[o.work]));blocked(r)
    r=await o.s.client.put(f'/api/v1/attendance/shifts/{o.rest}',json=dict(code=o.s.prefix+'rest',name='不能改成工作班',shift_kind='fixed',start_minute=540,end_minute=1080));blocked(r)
    assert (await o.s.db.get(AttendanceShift,o.rest,populate_existing=True)).shift_kind=='rest'


@pytest.mark.asyncio
async def test_old_snapshot_never_inherits_source_new_flag(rule):
    o=rule
    source=await o.s.db.get(ScheduleCompliance,o.sid);source.ot_day_rest_only=False;source.rest_day_no_rest_shift=True;await o.s.db.commit()
    v=await o.save();row=await o.s.db.get(ScheduleCalendarVersion,v['id'])
    value=dict(row.snapshot);value.pop('ot_day_rest_only');value.pop('overtime_day_kinds');row.snapshot=value;row.digest=digest(value)
    source=await o.s.db.get(ScheduleCompliance,o.sid);source.ot_day_rest_only=True;await o.s.db.commit()
    assert (await o.action(v)).status_code==409  # 旧版仍按原无条件限制核对现有工作班
    assert (await o.assign('2026-11-01',o.rest)).status_code==200
    assert (await o.assign('2026-11-07',o.rest)).status_code==200
    assert (await o.assign('2026-11-08',o.rest)).status_code==200
    assert (await o.action(v)).status_code==200
    row=await o.s.db.get(ScheduleCalendarVersion,v['id'],populate_existing=True);assert 'ot_day_rest_only' not in row.snapshot


@pytest.mark.asyncio
async def test_bad_legacy_source_and_changed_basis_fail_without_writes(rule):
    o=rule;v=(await o.action(await o.save())).json()
    legacy=AttendanceSpecial(employee_id=o.eid,special_type='overtime',start_date=date(2026,11,7),end_date=date(2026,11,7),hours=2,status='approved');o.s.db.add(legacy);await o.s.db.commit()
    blocked(await o.assign('2026-11-07',o.work))
    assert (await o.assign('2026-11-07',o.rest)).status_code==200
    c=await o.s.db.get(WorkCalendar,o.cid);c.rest_weekdays='6';await o.s.db.commit()
    r=await o.request('2026-11-08');iid=r.json()['instance_id'];blocked(await act(o.s,iid))
    assert (await o.s.db.get(FlowInstance,iid)).status=='pending'
    assert (await o.action(v,'stopped')).status_code==200
    assert (await act(o.s,iid)).status_code==200


@pytest.mark.asyncio
async def test_crossnight_requires_enabled_approval_ownership_start_day_only(rule):
    o=rule;assert (await o.assign('2026-11-07',o.rest)).status_code==200
    assert (await o.action(await o.save())).status_code==200
    r=await o.request(start_time='22:00',end_time='02:00',hours='4');iid=r.json()['instance_id'];blocked(await act(o.s,iid))
    from app.services import day_policies,day_policy_rules
    value=dict(day_policy_rules.DEFAULTS,scenario='overtime_approval',method='start_day',scope_type='employee',scope_values=[o.eid],name='隔离开始日归属')
    p=await day_policies.save(o.s.db,plan_id=None,value=value,start=date(2026,11,1),end=date(2026,11,8),actor=1)
    _,e,_=await day_policies.action(o.s.db,version_id=p.id,kind='enabled',checksum=p.digest,expected=0,actor=1);await o.s.db.commit()
    pid,checksum,event_id=p.id,p.digest,e.id
    assert (await act(o.s,iid)).status_code==200
    blocked(await o.assign('2026-11-07',o.work))
    # 8日并不是另一份加班，开始日归属不复制到结束日。
    assert (await o.assign('2026-11-08',o.work)).status_code==200
    await day_policies.action(o.s.db,version_id=pid,kind='stopped',checksum=checksum,expected=event_id,actor=1);await o.s.db.commit()
    blocked(await o.assign('2026-11-07',o.work))


@pytest.mark.asyncio
async def test_no_approval_nodes_still_checks_before_any_effect_commits(rule):
    o=rule;assert (await o.action(await o.save())).status_code==200
    r=await o.request(nodes=[]);blocked(r)
    assert await o.count(AttendanceSpecial)==0 and await o.count(OvertimeApprovalEffect)==0
