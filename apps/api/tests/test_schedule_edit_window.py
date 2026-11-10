"""明确启用的修改期限；仅使用服务器隔离 PostgreSQL。"""
from datetime import date,datetime,timezone
from types import SimpleNamespace
import pytest
import pytest_asyncio
from sqlalchemy import select
from app.models.attendance import ShiftSchedule,AttendanceShift
from app.models.schedule_edit import ScheduleEditVersion
from app.services import schedule_edit_window as service
from app.services.schedule_edit_window_rules import earliest_date,operation_day
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
BASE='/api/v1/attendance/settings/edit-window-versions'


@pytest.mark.parametrize('today,mode,expected',[
    ('2026-11-09','this_month','2026-11-01'),('2026-11-09','last_month','2026-10-01'),
    ('2026-01-01','last_month','2025-12-01'),('2024-03-01','last_month','2024-02-01')])
def test_month_start_boundaries(today,mode,expected):
    assert str(earliest_date(date.fromisoformat(today),mode))==expected


@pytest.mark.parametrize('moment,expected',[('2026-10-31T15:59:00+00:00','2026-10-31'),('2026-10-31T16:00:00+00:00','2026-11-01')])
def test_shanghai_day_boundary(moment,expected):
    assert str(operation_day(datetime.fromisoformat(moment)))==expected


def test_unsupported_mode_or_unreliable_clock_refused():
    with pytest.raises(ValueError):earliest_date(date(2026,11,9),'unknown')
    with pytest.raises(ValueError):operation_day(datetime(2026,11,9))
    with pytest.raises(ValueError):operation_day(datetime(2026,11,9,tzinfo=timezone.utc),'UTC')


@pytest_asyncio.fixture
async def edit_window(expanded,monkeypatch):
    s=expanded;s.set_scope('company');eid=s.people[0].id;sid=s.shift.id;other=s.people[3].id
    monkeypatch.setattr(service,'now_utc',lambda:datetime(2026,11,9,1,tzinfo=timezone.utc))
    async def source(mode='this_month',days=7):
        r=await s.client.post('/api/v1/attendance/settings/compliances',json=dict(name='隔离排班期限',
            edit_window=mode,edit_window_days=days if mode in ('next_n_days','day_of_month') else None,scope_type='employee',scope_values=[eid]))
        assert r.status_code==201,r.text
        return r.json()['id']
    async def save(mode='this_month',start='2026-10-01',end='2026-12-31'):
        src=await source(mode);d=(await s.client.get(f'{BASE}/sources/{src}')).json()['digest']
        r=await s.client.post(BASE,json=dict(source_id=src,expected_digest=d,start_date=start,end_date=end,employee_ids=[eid]))
        assert r.status_code==201,r.text
        return r.json()
    async def act(v,action='enabled'):
        return await s.client.post(f"{BASE}/{v['id']}/action",json=dict(action=action,
            expected_event_id=v['event_id'],reason='隔离核对后明确操作'))
    async def assign(items):
        return await s.client.post('/api/v1/attendance/schedule/assign',json={'items':[
            dict(employee_id=e,work_date=day,shift_id=sh) for e,day,sh in items]})
    async def current():
        return {(r.employee_id,str(r.work_date)):(r.shift_id,r.source) for r in (await s.db.scalars(
            select(ShiftSchedule).execution_options(populate_existing=True))).all()}
    yield SimpleNamespace(s=s,eid=eid,sid=sid,other=other,source=source,save=save,act=act,assign=assign,current=current)


def blocked(r):
    assert r.status_code==409 and r.json()['code']=='SCHEDULE_EDIT_WINDOW',r.text


@pytest.mark.asyncio
async def test_manual_old_new_and_other_employee_batch_is_atomic(edit_window):
    o=edit_window;v=await o.save();assert (await o.act(v)).status_code==200
    before=await o.current()
    blocked(await o.assign([(o.other,'2026-11-10',o.sid),(o.eid,'2026-11-10',o.sid),(o.eid,'2026-10-20',o.sid)]))
    assert await o.current()==before
    assert (await o.assign([(o.other,'2026-10-20',o.sid),(o.eid,'2026-11-01',o.sid)])).status_code==200


@pytest.mark.asyncio
async def test_cycle_and_clear_expired_rows_preserve_whole_batch(edit_window):
    o=edit_window
    assert (await o.assign([(o.eid,'2026-11-01',o.sid)])).status_code==200
    v=await o.save();assert (await o.act(v)).status_code==200;before=await o.current()
    r=await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],
        anchor_date='2026-10-31',end_date='2026-11-01',pattern=[o.sid]))
    blocked(r);assert await o.current()==before
    r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-10-01',end_date='2026-11-30'))
    blocked(r);assert await o.current()==before
    r=await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-11-01',end_date='2026-11-30'))
    assert r.status_code==200,r.text


@pytest.mark.asyncio
async def test_shift_name_allowed_but_time_and_status_changes_refused(edit_window):
    o=edit_window;v=await o.save();assert (await o.act(v)).status_code==200
    payload=dict(code=o.s.prefix,name='只改班次名称',start_minute=540,end_minute=1080)
    r=await o.s.client.put(f'/api/v1/attendance/shifts/{o.sid}',json=payload);assert r.status_code==200,r.text
    blocked(await o.s.client.put(f'/api/v1/attendance/shifts/{o.sid}',json=payload|{'start_minute':480}))
    shift=await o.s.db.get(AttendanceShift,o.sid,populate_existing=True)
    assert shift.name=='只改班次名称' and shift.start_minute==540 and shift.status=='active'
    blocked(await o.s.client.delete(f'/api/v1/attendance/shifts/{o.sid}'))
    assert (await o.s.client.post(f'/api/v1/attendance/shifts/{o.sid}/enable',json={})).status_code==200


@pytest.mark.asyncio
async def test_preview_history_and_explicit_stop_recover(edit_window):
    o=edit_window;v=await o.save()
    assert (await o.assign([(o.eid,'2026-10-20',o.sid)])).status_code==200
    r=await o.act(v);assert r.status_code==200;v=r.json()
    other=await o.save();r=await o.act(other);assert r.status_code==409 and r.json()['code']=='EDIT_WINDOW_VERSION_CONFLICT'
    r=await o.act(v,'stopped');assert r.status_code==200 and len(r.json()['history'])==2
    assert (await o.assign([(o.eid,'2026-10-20',o.sid)])).status_code==200


@pytest.mark.asyncio
async def test_last_month_first_day_inclusive_and_older_day_refused(edit_window):
    o=edit_window;v=await o.save('last_month',start='2026-09-01');assert (await o.act(v)).status_code==200
    assert (await o.assign([(o.eid,'2026-10-01',o.sid)])).status_code==200
    blocked(await o.assign([(o.eid,'2026-09-30',o.sid)]))


@pytest.mark.asyncio
async def test_each_save_uses_current_shanghai_day_not_client_day(edit_window,monkeypatch):
    o=edit_window;v=await o.save();assert (await o.act(v)).status_code==200
    monkeypatch.setattr(service,'now_utc',lambda:datetime(2026,10,31,15,59,tzinfo=timezone.utc))
    assert (await o.assign([(o.eid,'2026-10-20',o.sid)])).status_code==200
    monkeypatch.setattr(service,'now_utc',lambda:datetime(2026,10,31,16,0,tzinfo=timezone.utc))
    r=await o.s.client.post('/api/v1/attendance/schedule/assign',json={
        'operation_date':'2026-10-20','today':'2026-10-20','items':[dict(employee_id=o.eid,work_date='2026-10-20',shift_id=o.sid)]})
    blocked(r)
    assert '2026-11-01' in r.json()['message']


@pytest.mark.asyncio
async def test_bad_scope_does_not_block_unrelated_dates_and_permissions_hold(edit_window):
    o=edit_window;v=await o.save();assert (await o.act(v)).status_code==200
    row=await o.s.db.get(ScheduleEditVersion,v['id']);row.employee_ids=None;await o.s.db.commit()
    assert (await o.assign([(o.eid,'2027-01-05',o.sid)])).status_code==200
    blocked(await o.assign([(o.eid,'2026-10-20',o.sid)]))
    view=(await o.s.client.get(BASE)).json();assert view[0]['employee_ids']==[] and view[0]['data_issue']
    await o.s.db.refresh(o.s.people[0]);o.s.set_scope('self',permissions=frozenset({'attendance:write'}))
    assert (await o.s.client.get(BASE)).status_code==404
    assert (await o.act(v,'stopped')).status_code==404


@pytest.mark.asyncio
async def test_locked_period_prevents_version_enable(edit_window):
    o=edit_window;v=await o.save()
    r=await o.s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='隔离已锁期间',
        start_date='2026-10-20',end_date='2026-10-20',employee_ids=[o.eid],reason='核对后锁定'))
    assert r.status_code==201,r.text
    r=await o.act(v);assert r.status_code==409 and r.json()['code']=='ATTENDANCE_PERIOD_LOCKED'


@pytest.mark.asyncio
async def test_bad_source_empty_staff_and_reversed_dates_refused(edit_window):
    o=edit_window;src=await o.source();d=(await o.s.client.get(f'{BASE}/sources/{src}')).json()['digest']
    good=dict(source_id=src,expected_digest=d,start_date='2026-10-01',end_date='2026-12-31',employee_ids=[o.eid])
    for patch,status in [({'employee_ids':[]},422),({'employee_ids':[True]},422),({'expected_digest':'0'*64},404),({'end_date':'2026-09-30'},404)]:
        r=await o.s.client.post(BASE,json=good|patch);assert r.status_code==status,r.text
    unsupported=await o.source('next_n_days');from app.models.attendance import ScheduleCompliance
    legacy=await o.s.db.get(ScheduleCompliance,unsupported);legacy.edit_window_days=None;await o.s.db.commit()
    d=(await o.s.client.get(f'{BASE}/sources/{unsupported}')).json()['digest']
    r=await o.s.client.post(BASE,json=good|dict(source_id=unsupported,expected_digest=d));assert r.status_code==404,r.text
