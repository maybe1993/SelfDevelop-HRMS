"""明确启用的相邻排班检查；使用服务器隔离 PostgreSQL。"""
from datetime import date
from types import SimpleNamespace
import pytest
import pytest_asyncio
from sqlalchemy import select
from app.models.attendance import ShiftSchedule,AttendanceShift
from app.services.attendance_rules import Shift,ShiftSegment
from app.services.schedule_overlap import overlaps
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
BASE='/api/v1/attendance/settings/overlap-versions'


@pytest.mark.parametrize('end,start,expected',[(1800,300,True),(1800,360,False),(1800,361,False),(1440,0,False)])
def test_whole_shift_overlap_and_touching(end,start,expected):
    left=Shift('night','夜班',(ShiftSegment(1320,1500,'work'),ShiftSegment(1500,end,'rest')) if end>1500 else (ShiftSegment(1320,end,'work'),))
    right=Shift('day','次日班',(ShiftSegment(start,1080,'work'),))
    assert overlaps(left,right)==expected


@pytest_asyncio.fixture
async def overlap(expanded):
    s=expanded;s.set_scope('company');eid=s.people[0].id
    r=await s.client.post('/api/v1/attendance/shifts',json=dict(code=s.prefix+'-N',name='隔离夜班',
        start_minute=1320,end_minute=360,end_day_offset=1))
    assert r.status_code in (200,201),r.text
    night=r.json()['id']
    r=await s.client.post('/api/v1/attendance/settings/compliances',json=dict(name='隔离相邻检查',
        no_overlap_consecutive_days=True,scope_type='employee',scope_values=[eid]))
    assert r.status_code==201,r.text
    source=r.json()['id']
    async def save(ids=None,start='2026-10-20',end='2026-10-21'):
        d=(await s.client.get(f'{BASE}/sources/{source}')).json()['digest']
        r=await s.client.post(BASE,json=dict(source_id=source,expected_digest=d,
            start_date=start,end_date=end,employee_ids=ids or [eid]))
        assert r.status_code==201,r.text
        return r.json()
    async def act(row,action='enabled'):
        return await s.client.post(f"{BASE}/{row['id']}/action",json=dict(
            expected_event_id=row['event_id'],action=action,reason='隔离核对后明确操作'))
    async def assign(items):
        return await s.client.post('/api/v1/attendance/schedule/assign',json={'items':[
            dict(employee_id=e,work_date=d,shift_id=sh) for e,d,sh in items]})
    async def current():
        return {(r.employee_id,str(r.work_date)):r.shift_id for r in (await s.db.scalars(
            select(ShiftSchedule).execution_options(populate_existing=True))).all()}
    yield SimpleNamespace(s=s,eid=eid,night=night,dayid=s.shift.id,other=s.people[3].id,source=source,save=save,act=act,assign=assign,current=current)


def blocked(r):
    assert r.status_code==409 and r.json()['code']=='SCHEDULE_OVERLAP',r.text


@pytest.mark.asyncio
async def test_manual_batch_rolls_back_and_other_staff_keep_behavior(overlap):
    o=overlap;v=await o.save();assert (await o.act(v)).status_code==200
    before=await o.current()
    # 次日凌晨05点开始，与前日夜班至06点相交。
    early=AttendanceShift(code=o.s.prefix+'-E',name='隔离早班',start_minute=300,end_minute=600)
    o.s.db.add(early);await o.s.db.commit();early_id=early.id
    blocked(await o.assign([(o.other,'2026-10-21',early_id),
        (o.eid,'2026-10-20',o.night),(o.eid,'2026-10-21',early_id)]))
    assert await o.current()==before
    assert (await o.assign([(o.other,'2026-10-20',o.night),
        (o.other,'2026-10-21',early_id)])).status_code==200


@pytest.mark.asyncio
async def test_cycle_checks_final_state_and_rolls_back_written_rows(overlap):
    o=overlap
    # 夜班延长至次日10点，与次日09点开始的白班相交。
    shift=await o.s.db.get(AttendanceShift,o.night);shift.end_minute=600
    await o.s.db.commit()
    v=await o.save();assert (await o.act(v)).status_code==200
    before=await o.current()
    r=await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],
        anchor_date='2026-10-20',end_date='2026-10-21',pattern=[o.night,o.dayid]))
    blocked(r);assert await o.current()==before
    # 整批最终均为白班，不按写入顺序对中间状态误判。
    assert (await o.assign([(o.eid,'2026-10-20',o.dayid),(o.eid,'2026-10-21',o.dayid)])).status_code==200


@pytest.mark.asyncio
async def test_preview_does_not_enable_and_bad_existing_schedule_blocks_enable(overlap):
    o=overlap
    shift=await o.s.db.get(AttendanceShift,o.night);shift.end_minute=600
    await o.s.db.commit()
    items=[(o.eid,'2026-10-20',o.night),(o.eid,'2026-10-21',o.dayid)]
    assert (await o.assign(items)).status_code==200
    v=await o.save()
    assert (await o.assign(items)).status_code==200
    blocked(await o.act(v))
    rows=(await o.s.client.get(BASE)).json();assert rows[0]['state']=='preview_only'
    assert (await o.assign([(o.eid,'2026-10-20',o.dayid)])).status_code==200
    assert (await o.act(v)).status_code==200


@pytest.mark.asyncio
async def test_shift_edit_cannot_bypass_check_and_touching_is_allowed(overlap):
    o=overlap
    assert (await o.assign([(o.eid,'2026-10-20',o.night),(o.eid,'2026-10-21',o.dayid)])).status_code==200
    v=await o.save();assert (await o.act(v)).status_code==200
    payload=dict(code=o.s.prefix+'-N',name='隔离夜班',start_minute=1320,end_minute=600,end_day_offset=1)
    blocked(await o.s.client.put(f'/api/v1/attendance/shifts/{o.night}',json=payload))
    shift=await o.s.db.get(AttendanceShift,o.night,populate_existing=True);assert shift.end_minute==360
    payload['end_minute']=540
    assert (await o.s.client.put(f'/api/v1/attendance/shifts/{o.night}',json=payload)).status_code==200


@pytest.mark.asyncio
async def test_version_conflict_stop_history_and_permissions(overlap):
    o=overlap;v=await o.save();r=await o.act(v);assert r.status_code==200;v=r.json()
    newer=await o.save();r=await o.act(newer);assert r.status_code==409 and r.json()['code']=='OVERLAP_VERSION_CONFLICT'
    r=await o.act(v,'stopped');assert r.status_code==200 and len(r.json()['history'])==2
    assert (await o.act(newer)).status_code==200
    await o.s.db.refresh(o.s.people[0])
    o.s.set_scope('self',permissions=frozenset({'attendance:write','portal:access'}))
    assert (await o.s.client.get(BASE)).status_code==404
    assert (await o.act(newer,'stopped')).status_code==404


@pytest.mark.asyncio
async def test_locked_dates_refuse_rule_changes_and_unrelated_dates_unchanged(overlap):
    o=overlap;v=await o.save()
    lock=await o.s.client.post('/api/v1/attendance/settings/period-locks',json=dict(name='已核对日期',
        start_date='2026-10-20',end_date='2026-10-20',employee_ids=[o.eid],reason='核对后锁定'))
    assert lock.status_code==201,lock.text
    r=await o.act(v);assert r.status_code==409 and r.json()['code']=='ATTENDANCE_PERIOD_LOCKED'
    # 未启用新版本，不改变锁定之外旧排班行为。
    assert (await o.assign([(o.eid,'2026-10-23',o.night),(o.eid,'2026-10-24',o.dayid)])).status_code==200


@pytest.mark.asyncio
async def test_damaged_employee_list_outside_dates_does_not_block_unrelated_schedule(overlap):
    o=overlap;v=await o.save();assert (await o.act(v)).status_code==200
    from app.models.schedule_overlap import ScheduleOverlapVersion
    row=await o.s.db.get(ScheduleOverlapVersion,v['id']);row.employee_ids=None
    await o.s.db.commit()
    r=await o.assign([(o.eid,'2026-10-25',o.dayid)])
    assert r.status_code==200,r.text
    unrelated=await o.save(start='2026-10-25',end='2026-10-26')
    assert (await o.act(unrelated)).status_code==200


@pytest.mark.asyncio
async def test_damaged_employee_list_in_dates_has_readable_error_and_no_write(overlap):
    o=overlap;v=await o.save();assert (await o.act(v)).status_code==200
    from app.models.schedule_overlap import ScheduleOverlapVersion
    row=await o.s.db.get(ScheduleOverlapVersion,v['id']);row.employee_ids=None
    await o.s.db.commit();before=await o.current()
    view=await o.s.client.get(BASE)
    assert view.status_code==200 and view.json()[0]['employee_ids']==[]
    assert '员工名单无法核对' in view.json()[0]['data_issue']
    r=await o.assign([(o.eid,'2026-10-21',o.dayid)])
    blocked(r)
    assert '员工名单无法核对' in r.json()['message'],r.text
    assert await o.current()==before
    another=await o.save()
    activation=await o.act(another)
    blocked(activation)
    assert '员工名单无法核对' in activation.json()['message']


@pytest.mark.asyncio
async def test_overlap_message_identifies_employee_and_version_in_plain_language(overlap):
    o=overlap;v=await o.save();assert (await o.act(v)).status_code==200
    from app.models.system import Employee
    emp=await o.s.db.get(Employee,o.eid);label=emp.name;number=emp.employee_no
    shift=await o.s.db.get(AttendanceShift,o.night);shift.end_minute=600
    await o.s.db.commit()
    r=await o.assign([(o.eid,'2026-10-20',o.night),(o.eid,'2026-10-21',o.dayid)])
    blocked(r)
    assert label in r.json()['message'] and number in r.json()['message']
    assert '第1版' in r.json()['message']
