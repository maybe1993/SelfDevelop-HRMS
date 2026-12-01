"""请假额度只用隔离合成资料，不访问正式业务库。"""
from datetime import date,timedelta
from decimal import Decimal
from copy import deepcopy
import pytest
from sqlalchemy import select,func
from tests.test_approval_completion import completion,act
from tests.test_request_contract import requests_sample,concurrent_requests
from tests.test_hs01_scope import sample
from tests.test_hs02_sessions import accounts
from app.models.attendance import LeaveUsage,LeaveQuota,LeaveRecord,LeaveType,ShiftSchedule,AttendanceShift
from app.models.approval import FlowInstance,FlowNodeInstance,ApprovalBusinessEffect
from app.services.leave_charge import calculate_charge
from app.services.attendance_rules import Shift,ShiftSegment

def detail(start='2026-12-31',end='2027-01-01',**kw):
    return {'start_date':start,'end_date':end,'start_time':'00:00','end_time':'24:00',**kw}

def test_natural_year_split_and_fraction_precision():
    c=calculate_charge(detail(start_time='12:00',end_time='06:00'),'natural_day',{})
    assert c['allocations']=={'2026':'0.500000','2027':'0.250000'} and c['minutes']==1080

def test_workday_rest_break_and_year_split():
    work=Shift(code='d',name='白班',segments=(ShiftSegment(540,720,'work'),ShiftSegment(720,780,'rest'),ShiftSegment(780,1080,'work')))
    rest=Shift(code='r',name='休息',segments=(),day_type='rest')
    c=calculate_charge(detail(),'workday',{date(2026,12,30):rest,date(2026,12,31):work,date(2027,1,1):work})
    assert c['allocations']=={'2026':'1.000000','2027':'1.000000'} and c['minutes']==960
    c=calculate_charge(detail(start='2026-12-30',end='2026-12-31'),'workday',{date(2026,12,30):rest,date(2026,12,31):work})
    assert c['days']=='1.000000'

def test_night_quota_belongs_to_scheduled_work_date():
    night=Shift(code='n',name='夜班',segments=(ShiftSegment(1320,1560,'work'),ShiftSegment(1560,1620,'rest'),ShiftSegment(1620,1860,'work')))
    rest=Shift(code='r',name='休息',segments=(),day_type='rest')
    c=calculate_charge(detail(start_time='22:00',end_time='07:00'),'workday',{date(2026,12,30):rest,date(2026,12,31):night,date(2027,1,1):rest})
    assert c['allocations']=={'2026':'1.000000'} and c['minutes']==480
    split=calculate_charge(detail(start_time='22:00',end_time='07:00'),'workday',
                           {date(2026,12,30):rest,date(2026,12,31):night,date(2027,1,1):rest},
                           actual_year_split=True)
    assert split['allocations']=={'2026':'0.250000','2027':'0.750000'}
    assert split['minutes']==480 and split['days']==c['days']

def test_old_night_break_crossing_midnight_is_subtracted():
    from types import SimpleNamespace
    from app.services.leave_charge import shift_from_row
    row=SimpleNamespace(shift_kind='fixed',segments_json=None,start_minute=1320,end_minute=420,start_day_offset=0,end_day_offset=0,break_start_minute=1380,break_end_minute=60,code='n',name='夜班')
    shift=shift_from_row(row)
    c=calculate_charge(detail(start_time='22:00',end_time='07:00'),'workday',{date(2026,12,31):shift,date(2027,1,1):Shift(code='r',name='休息',segments=(),day_type='rest')})
    assert c['minutes']==420 and c['days']=='1.000000'

@pytest.mark.asyncio
async def test_expiry_rule_stays_blocked_until_supported(completion):
    s=completion
    lt=(await s.db.execute(select(LeaveType).where(LeaveType.key=='personal'))).scalar_one();lt.expiry_months=12;await s.db.commit()
    r,b=await s.create();assert r.status_code==409 and '到期' in r.text
    assert not (await s.db.execute(select(LeaveUsage))).scalars().all()

async def quota(s,amount=2):
    lt=(await s.db.execute(select(LeaveType).where(LeaveType.key=='personal'))).scalar_one();lt.quota_mode='annual'
    q=LeaveQuota(employee_id=s.people[0].id,leave_type='personal',year=2026,granted_days=amount,used_days=0);s.db.add(q);await s.db.commit();return q

@pytest.mark.asyncio
async def test_reserve_approve_retry_and_cancel_release(completion):
    s=completion;q=await quota(s);r,b=await s.create(detail={'days':99});assert r.status_code==201,r.text;iid=r.json()['instance_id']
    await s.db.refresh(q);assert q.reserved_days==1 and q.used_days==0
    view=await s.client.get('/api/v1/attendance/leave-quotas?year=2026')
    assert view.status_code==200 and view.json()['items'][0]['employee_name']==s.people[0].name
    assert view.json()['items'][0]['reserved_days']==1 and view.json()['items'][0]['remaining_days']==1
    inst=await s.db.get(FlowInstance,iid);assert inst.form_snapshot['days']=='1'
    retry=await s.client.post('/api/v1/my/requests',json=b);assert retry.status_code==201 and retry.json()['idempotent']
    r=await act(s,iid);assert r.status_code==200 and r.json()['status']=='approved',r.text
    await s.db.refresh(q);assert q.used_days==1 and q.reserved_days==0
    row=(await s.db.execute(select(LeaveRecord))).scalar_one()
    r=await s.client.patch(f'/api/v1/attendance/leaves/{row.id}',json={'status':'cancelled'});assert r.status_code==200,r.text
    await s.db.refresh(q);assert q.used_days==0 and q.reserved_days==0
    r=await s.client.patch(f'/api/v1/attendance/leaves/{row.id}',json={'status':'cancelled'});assert r.status_code==200
    await s.db.refresh(q);assert q.used_days==0

@pytest.mark.asyncio
@pytest.mark.parametrize('ending',['reject','withdraw','terminate'])
async def test_endings_release_reserved_and_repeat_does_not_release_twice(completion,ending,monkeypatch):
    s=completion;q=await quota(s);r,b=await s.create();iid=r.json()['instance_id']
    if ending=='reject':r=await act(s,iid,'reject')
    elif ending=='withdraw':r=await s.client.post(f'/api/v1/my/requests/{iid}/withdraw',json={})
    else:
        # completion指定主体只核对额度释放；真实登录及等待收权另有独立检查。
        # 仅该次管理端终止覆盖模块登录，不影响reject/withdraw或其他请求。
        import app.api.flow as flow_api
        async def trusted_quota_identity(*args,**kwargs):return None
        with monkeypatch.context() as quota_scope:
            quota_scope.setattr(flow_api,'current_login',trusted_quota_identity)
            r=await s.client.post(f'/api/v1/flow/instances/{iid}/terminate',json={'reason':'隔离测试'})
    assert r.status_code==200,r.text
    await s.db.refresh(q);assert q.reserved_days==q.used_days==0
    if ending=='reject':
        r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={});assert r.status_code==200,r.text
        await s.db.refresh(q);assert q.reserved_days==1

@pytest.mark.asyncio
async def test_insufficient_overlap_and_grant_reduction_never_partially_change(completion):
    s=completion;q=await quota(s,1);eid=s.people[0].id;r,b=await s.create();assert r.status_code==201
    r,b=await s.create();assert r.status_code==409 and '已有' in r.text
    r,b=await s.create(detail={'start_date':'2026-11-03','end_date':'2026-11-03'});assert r.status_code==409 and '不足' in r.text
    r=await s.client.post('/api/v1/attendance/leave-quotas/grant',json={'year':2026,'items':[{'employee_id':eid,'leave_type':'personal','granted_days':0}]});assert r.status_code==409,r.text
    await s.db.refresh(q);assert q.granted_days==q.reserved_days==1 and q.used_days==0
    assert (await s.db.execute(select(func.count(FlowInstance.id)))).scalar_one()==1

@pytest.mark.asyncio
async def test_schedule_change_at_final_approval_rolls_back_and_keeps_reservation(completion):
    s=completion;q=await quota(s);r,b=await s.create();iid=r.json()['instance_id']
    shift=(await s.db.execute(select(AttendanceShift).where(AttendanceShift.code==s.prefix+'shift'))).scalar_one();shift.end_minute=1020;await s.db.commit()
    r=await act(s,iid);assert r.status_code==409 and '变化' in r.text,r.text
    await s.db.refresh(q);inst=await s.db.get(FlowInstance,iid)
    assert q.reserved_days==1 and q.used_days==0 and inst.status=='pending'
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()

@pytest.mark.asyncio
async def test_missing_schedule_blocks_before_flow_and_counter(completion):
    s=completion;q=await quota(s);from sqlalchemy import delete
    await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.people[0].id,ShiftSchedule.work_date==date(2026,11,2)));await s.db.commit()
    r,b=await s.create();assert r.status_code==409 and '排班' in r.text
    await s.db.refresh(q);assert q.reserved_days==q.used_days==0
    assert not (await s.db.execute(select(FlowInstance))).scalars().all()

@pytest.mark.asyncio
async def test_historical_records_are_not_silently_backcharged(completion):
    s=completion;q=await quota(s)
    s.db.add(LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=date(2026,1,2),end_date=date(2026,1,2),leave_days=1,status='approved'));await s.db.commit()
    r,b=await s.create();assert r.status_code==409 and '历史' in r.text
    await s.db.refresh(q);assert q.used_days==q.reserved_days==0

@pytest.mark.asyncio
async def test_cross_year_reserves_both_years_atomically(completion):
    s=completion;q=await quota(s,2)
    lt=(await s.db.execute(select(LeaveType).where(LeaveType.key=='personal'))).scalar_one();lt.count_mode='natural_day';lt.min_unit='hour';await s.db.commit()
    patch={'start_date':'2026-12-31','end_date':'2027-01-01','start_time':'12:00','end_time':'06:00'}
    r,b=await s.create(detail=patch);assert r.status_code==409 and '2027' in r.text
    await s.db.refresh(q);assert q.reserved_days==0
    eid=q.employee_id;s.db.add(LeaveQuota(employee_id=eid,leave_type='personal',year=2027,granted_days=1,used_days=0));await s.db.commit()
    r,b=await s.create(detail=patch);assert r.status_code==201,r.text
    rows=(await s.db.execute(select(LeaveQuota).where(LeaveQuota.employee_id==eid).order_by(LeaveQuota.year))).scalars().all()
    assert [r.reserved_days for r in rows]==[Decimal('.5'),Decimal('.25')]
    done=await act(s,r.json()['instance_id']);assert done.status_code==200,done.text
    for q in rows:await s.db.refresh(q)
    assert [r.used_days for r in rows]==[Decimal('.5'),Decimal('.25')] and all(r.reserved_days==0 for r in rows)


@pytest.mark.asyncio
async def test_quota_version_change_preserves_reservation_and_rejection_releases_it(completion):
    from tests.test_day_policies import BASE,enable
    from app.services.day_policy_rules import DEFAULTS
    s=completion
    q=await quota(s)
    eid=s.people[0].id
    payload=dict(DEFAULTS,name='合成额度分年',scenario='leave_quota',method='actual_year_split',
                 scope_type='employee',scope_values=[eid],effective_from='2026-01-01',effective_to='2026-12-31')
    saved=await s.client.post(BASE,json=payload)
    assert saved.status_code==201,saved.text
    enabled=await enable(s,saved.json())
    assert enabled.status_code==200,enabled.text
    r,_=await s.create()
    assert r.status_code==201,r.text
    iid=r.json()['instance_id']
    usage=(await s.db.execute(select(LeaveUsage).where(LeaveUsage.instance_id==iid))).scalar_one()
    assert usage.calculation['quota_day_policy']['event_id']==enabled.json()['event_id']
    stopped=await enable(s,enabled.json(),'stopped')
    assert stopped.status_code==200,stopped.text
    resumed=await enable(s,stopped.json())
    assert resumed.status_code==200,resumed.text
    denied=await act(s,iid)
    assert denied.status_code==409 and '分年方案已变化' in denied.text,denied.text
    await s.db.refresh(q)
    assert q.reserved_days==1 and q.used_days==0
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()
    rejected=await act(s,iid,'reject')
    assert rejected.status_code==200,rejected.text
    await s.db.refresh(q)
    assert q.reserved_days==0 and q.used_days==0

@pytest.mark.asyncio
async def test_distinct_concurrent_requests_cannot_overbook(concurrent_requests):
    import asyncio
    from uuid import uuid4
    from app.models.system import User
    from tests.test_request_contract import DETAILS
    s=concurrent_requests
    async with s.factory() as db:
        user=await db.get(User,s.uid);eid=user.employee_id
        db.add(LeaveQuota(employee_id=eid,leave_type='personal',year=2026,granted_days=1,used_days=0));await db.commit()
    a,_=await s.login();b,_=await s.login()
    bodies=[{'request_type':'leave','title':'不同申请并发抢额度','request_id':str(uuid4()),'detail':{**DETAILS['leave'],'start_date':day,'end_date':day}} for day in ('2026-11-02','2026-11-03')]
    responses=await asyncio.gather(*[c.post('/api/v1/my/requests',json=body) for c,body in zip((a,b),bodies)])
    assert sorted(r.status_code for r in responses)==[201,409],[r.text for r in responses]
    async with s.factory() as db:
        q=(await db.execute(select(LeaveQuota).where(LeaveQuota.employee_id==eid))).scalar_one()
        assert q.reserved_days==1 and q.used_days==0

@pytest.mark.asyncio
async def test_final_storage_failure_preserves_reserved_quota(completion,monkeypatch):
    import app.services.leave_usage as service
    s=completion;q=await quota(s);r,b=await s.create();iid=r.json()['instance_id'];original=service.consume
    async def broken(db,inst,row):
        await original(db,inst,row)
        raise service.LeaveUsageError('隔离注入：额度转已用后失败')
    monkeypatch.setattr(service,'consume',broken)
    r=await act(s,iid);assert r.status_code==409
    await s.db.refresh(q);inst=await s.db.get(FlowInstance,iid)
    assert q.reserved_days==1 and q.used_days==0 and inst.status=='pending'
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()

@pytest.mark.asyncio
async def test_manual_entry_cannot_bypass_reservation_and_cancel_restores(completion):
    s=completion;q=await quota(s,1);eid=q.employee_id;r,b=await s.create();iid=r.json()['instance_id']
    body={'employee_id':eid,'leave_type':'personal','start_date':'2026-11-03','end_date':'2026-11-03','leave_days':1}
    r=await s.client.post('/api/v1/attendance/leaves',json=body);assert r.status_code==409,r.text
    await s.db.refresh(q);assert q.reserved_days==1 and q.used_days==0
    assert (await s.client.post(f'/api/v1/my/requests/{iid}/withdraw',json={})).status_code==200
    r=await s.client.post('/api/v1/attendance/leaves',json=body);assert r.status_code==201,r.text;rid=r.json()['id']
    await s.db.refresh(q);assert q.used_days==1 and q.reserved_days==0
    assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'cancelled'})).status_code==200
    await s.db.refresh(q);assert q.used_days==0
    assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'approved'})).status_code==200
    await s.db.refresh(q);assert q.used_days==1

@pytest.mark.asyncio
async def test_failed_resubmit_keeps_rejected_state_and_zero_reservation(completion):
    s=completion;q=await quota(s,1);r,b=await s.create();iid=r.json()['instance_id'];await act(s,iid,'reject')
    r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={'detail':{'end_date':'2026-11-03'}})
    assert r.status_code==409,r.text
    await s.db.refresh(q);inst=await s.db.get(FlowInstance,iid)
    assert q.reserved_days==q.used_days==0 and inst.status=='rejected'

@pytest.mark.asyncio
async def test_approval_and_withdraw_race_has_one_winner(concurrent_requests):
    import asyncio
    from uuid import uuid4
    from app.models.system import User
    from tests.test_request_contract import DETAILS
    s=concurrent_requests;employee,_=await s.login();admin,_=await s.login(is_admin=True)
    async with s.factory() as db:
        user=await db.get(User,s.uid);eid=user.employee_id
        db.add(LeaveQuota(employee_id=eid,leave_type='personal',year=2026,granted_days=1,used_days=0));await db.commit()
    r=await employee.post('/api/v1/my/requests',json={'request_type':'leave','title':'批准撤回并发','request_id':str(uuid4()),'detail':DETAILS['leave']});iid=r.json()['instance_id']
    async with s.factory() as db:
        node=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid))).scalar_one();nid=node.id
    responses=await asyncio.gather(admin.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}),employee.post(f'/api/v1/my/requests/{iid}/withdraw',json={}))
    assert sorted(r.status_code for r in responses)==[200,404],[r.text for r in responses]
    async with s.factory() as db:
        inst=await db.get(FlowInstance,iid);q=(await db.execute(select(LeaveQuota).where(LeaveQuota.employee_id==eid))).scalar_one()
        assert q.reserved_days==0
        assert q.used_days==(1 if inst.status=='approved' else 0)
        assert inst.status in ('approved','withdrawn')


@pytest.mark.asyncio
async def test_half_hour_overdraft_is_reserved_consumed_and_visible(completion):
    s = completion
    q = await quota(s, 0)
    kind = await s.db.scalar(select(LeaveType).where(LeaveType.key == 'personal'))
    kind.balance_unit = 'hour'
    kind.balance_step = Decimal('.5')
    kind.allow_overdraft = True
    kind.overdraft_limit = Decimal('.5')
    await s.db.commit()

    request = {'start_time':'13:00', 'end_time':'13:15'}
    refused, _ = await s.create(detail=request)
    assert refused.status_code == 409 and '步长' in refused.text
    request['end_time'] = '13:30'
    accepted, _ = await s.create(detail=request)
    assert accepted.status_code == 201, accepted.text
    approved = await act(s, accepted.json()['instance_id'])
    assert approved.status_code == 200, approved.text
    balance = (await s.client.get('/api/v1/attendance/leave-quotas?year=2026')).json()['items'][0]
    assert balance['balance_unit'] == 'hour' and balance['remaining_amount'] == -.5
    assert balance['used_amount'] == .5 and balance['reserved_amount'] == 0
    refused, _ = await s.create(detail={'start_time':'14:00', 'end_time':'14:30'})
    assert refused.status_code == 409 and '额度不足' in refused.text
    await s.db.refresh(q)
    assert q.used_days == Decimal('.0625') and q.reserved_days == 0
