"""独立服务器真实登录检查。待批沿用原排班，锁定拦截不消耗最终待办。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import AttendanceShift, ScheduleCompliance, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.schedule_change import ScheduleChangeEvent, ScheduleChangeRequest, ScheduleChangeVersion
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login

BASE = '/api/v1/attendance/schedule'
VERSIONS = '/api/v1/attendance/settings/schedule-change-versions'
LOCKS = '/api/v1/attendance/settings/period-locks'


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest_asyncio.fixture
async def change(contract_directory_reads):
    s = contract_directory_reads
    day = (date.today() + timedelta(days=6)).isoformat()
    prefix = uuid4().hex[:10]
    s.day, s.eid, s.flow, s.source = day, s.cd_people[0], None, None
    s.shift_ids = []
    s.writer = await role_login(s, ['attendance:read', 'attendance:write','portal:access'], {})
    try:
        for code, name, start, end, offset in [('d','演示白班',540,1080,0),('n','演示夜班',1260,360,1)]:
            result = ok(await s.a.post('/api/v1/attendance/shifts', json={'code':prefix+code, 'name':name,
                'start_minute':start,'end_minute':end,'end_day_offset':offset}),201)
            s.shift_ids.append(result['id'])
        s.old, s.new = s.shift_ids
        ok(await s.writer.post(BASE+'/assign', json={'items':[{'employee_id':s.eid,'work_date':day,'shift_id':s.old}]}))
        value = ok(await s.a.post('/api/v1/attendance/settings/compliances', json={'name':prefix,
            'approval_enabled':True,'scope_type':'employee','scope_values':[s.eid]}),201)
        s.source = value['id']
        review = {'id':'review','name':'核对调班','type':'approval','approver_rule':{'type':'specified_user','user_ids':[s.aid]}}
        definition = {'nodes':[review,{'id':'end','type':'end','name':'结束'}],
                      'config':{'auto_pass_same_person':False,'auto_pass_approved':False}}
        value = ok(await s.a.post('/api/v1/flow/templates', json={'business_type':'schedule_change',
                       'name':prefix,'definition':definition}),201)
        s.flow = value['id']
        ok(await s.a.post(f'/api/v1/flow/templates/{s.flow}/publish', json={}))
        yield s
    finally:
        async with s.factory() as db:
            if s.flow:
                versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id==s.flow)
                instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
                for model in (FlowCC,FlowActionLog,FlowNodeInstance,ScheduleChangeRequest):
                    await db.execute(delete(model).where(model.instance_id.in_(instances)))
                await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id.in_(versions)))
                await db.execute(update(FlowTemplate).where(FlowTemplate.id==s.flow).values(current_version_id=None))
                await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id==s.flow))
                await db.execute(delete(FlowTemplate).where(FlowTemplate.id==s.flow))
            if s.source:
                vids = select(ScheduleChangeVersion.id).where(ScheduleChangeVersion.source_id==s.source)
                await db.execute(delete(ScheduleChangeEvent).where(ScheduleChangeEvent.version_id.in_(vids)))
                await db.execute(delete(ScheduleChangeVersion).where(ScheduleChangeVersion.source_id==s.source))
                await db.execute(delete(ScheduleCompliance).where(ScheduleCompliance.id==s.source))
            lock_ids = select(AttendanceLock.id).where(AttendanceLock.name==prefix)
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(lock_ids)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.name==prefix))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id.in_(s.shift_ids)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(s.shift_ids)))
            await db.commit()


async def read(s):
    result = ok(await s.writer.get(BASE, params={'employee_id':s.eid,'start_date':s.day,'end_date':s.day}))
    [row] = result['items']
    return row


async def employee_shift(s):
    response = await s.writer.get('/api/v1/my/attendance/summary',
                                  params={'period':s.day[:7],'employee_id':s.cd_people[1]})
    [row] = ok(response)['schedule']
    assert row['work_date'] == s.day
    return row


async def enable(s):
    proof = ok(await s.a.get(f'{VERSIONS}/sources/{s.source}'))
    params = {'source_id':s.source,'expected_digest':proof['digest'],'employee_ids':[s.eid],
              'start_date':s.day,'end_date':s.day}
    assert (await s.a.post(VERSIONS,json={**params,'employee_ids':[s.cd_people[1]]})).status_code >= 400
    version = ok(await s.a.post(VERSIONS,json=params),201)
    assert not (await read(s))['schedule_change_approval_required']
    ok(await s.a.post(f"{VERSIONS}/{version['id']}/action",json={'action':'enabled','expected_event_id':0,'reason':'明确启用'}))
    assert (await read(s))['schedule_change_approval_required']
    return version['id']


def payload(s):
    return {'employee_id':s.eid,'work_date':s.day,'expected_shift_id':s.old,'new_shift_id':s.new,
            'reason':'生产安排调整','request_id':str(uuid4())}


async def pending(s, iid):
    async with s.factory() as db:
        return (await db.scalars(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id==iid,
            FlowNodeInstance.status=='pending',FlowNodeInstance.assignee_id==s.aid))).one()


@pytest.mark.asyncio
async def test_change_requires_active_version_and_preserves_current_shift_on_rejection(change):
    s=change
    assert (await s.writer.post(BASE+'/change-requests',json=payload(s))).status_code==409
    await enable(s)
    request=payload(s)
    created=ok(await s.writer.post(BASE+'/change-requests',json=request),201)
    assert created['status']=='pending' and (await read(s))['shift_id']==s.old
    assert (await employee_shift(s))['shift_name']=='演示白班'
    assert ok(await s.writer.post(BASE+'/change-requests',json=request),201)['instance_id']==created['instance_id']
    nid=await pending(s,created['instance_id'])
    assert ok(await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'reject','comment':'保留白班'}))['status']=='rejected'
    assert (await read(s))['shift_id']==s.old


@pytest.mark.asyncio
async def test_locked_final_vote_preserves_original_and_same_task_can_retry_after_unlock(change):
    s=change
    await enable(s)
    iid=ok(await s.writer.post(BASE+'/change-requests',json=payload(s)),201)['instance_id']
    nid=await pending(s,iid)
    # 未改变班次的循环排班不会把来源改成“循环排班”，也不会让待批单失效。
    ok(await s.writer.post(BASE+'/cycle',json={'employee_ids':[s.eid],'anchor_date':s.day,
        'end_date':s.day,'pattern':[s.old]}))
    assert (await read(s))['source']=='manual'
    async with s.factory() as db:
        name=(await db.get(ScheduleCompliance,s.source)).name
    lock=ok(await s.a.post(LOCKS,json={'name':name,'start_date':s.day,'end_date':s.day,'employee_ids':[s.eid],'reason':'核对测试'}),201)
    failed=await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})
    assert failed.status_code==409 and failed.json()['code']=='ATTENDANCE_PERIOD_LOCKED'
    assert await pending(s,iid)==nid and (await read(s))['shift_id']==s.old
    async with s.factory() as db:
        assert not (await db.get(ScheduleChangeRequest,iid)).applied
        assert await db.scalar(select(FlowActionLog.id).where(FlowActionLog.instance_id==iid,FlowActionLog.action=='approve')) is None
    ok(await s.a.post(f"{LOCKS}/{lock['id']}/unlock",json={'expected_event_id':lock['event_id'],'reason':'已核对调班'}))
    assert ok(await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}))['status']=='approved'
    row=await read(s)
    assert row['shift_id']==s.new and row['source']=='approval'
    current=await employee_shift(s)
    assert current['shift_name']=='演示夜班' and current['end_day_offset']==1
    async with s.factory() as db:
        assert (await db.get(ScheduleChangeRequest,iid)).applied


@pytest.mark.asyncio
async def test_confirmed_dates_protect_all_direct_changes_but_allow_initial_schedule(change):
    s=change
    await enable(s)
    unprotected=s.cd_people[1]
    response=await s.writer.post(BASE+'/assign',json={'items':[
        {'employee_id':unprotected,'work_date':s.day,'shift_id':s.old},
        {'employee_id':s.eid,'work_date':s.day,'shift_id':s.new}]})
    assert response.status_code==409
    assert (await s.writer.post(BASE+'/cycle',json={'employee_ids':[s.eid],'anchor_date':s.day,
        'end_date':s.day,'pattern':[s.new]})).status_code==409
    assert (await s.writer.delete(BASE,params={'start_date':s.day,'end_date':s.day,'employee_id':s.eid})).status_code==409
    assert (await read(s))['shift_id']==s.old
    rows=ok(await s.writer.get(BASE,params={'employee_id':unprotected,'start_date':s.day,'end_date':s.day}))['items']
    assert rows==[]
    ok(await s.writer.post(BASE+'/assign',json={'items':[{'employee_id':unprotected,'work_date':s.day,'shift_id':s.new}]}))
    reader=await role_login(s,['attendance:read'],{})
    assert (await reader.post(BASE+'/change-requests',json=payload(s))).status_code==403

@pytest.mark.asyncio
async def test_replaced_policy_or_stale_request_cannot_overwrite_another_approved_change(change):
    s = change
    vid = await enable(s)
    first = ok(await s.writer.post(BASE+'/change-requests', json=payload(s)),201)['instance_id']
    second = ok(await s.writer.post(BASE+'/change-requests', json=payload(s)),201)['instance_id']
    nid = await pending(s,first)
    assert ok(await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}))['status']=='approved'
    nid = await pending(s,second)
    response = await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})
    assert response.status_code==409 and (await read(s))['shift_id']==s.new
    assert await pending(s,second)==nid
    back = {**payload(s),'expected_shift_id':s.new,'new_shift_id':s.old}
    iid=ok(await s.writer.post(BASE+'/change-requests',json=back),201)['instance_id']
    [version] = ok(await s.a.get(VERSIONS))
    stopped=ok(await s.a.post(f'{VERSIONS}/{vid}/action', json={'action':'stopped',
               'expected_event_id':version['event_id'],'reason':'重新核对'}))
    ok(await s.a.post(f'{VERSIONS}/{vid}/action', json={'action':'enabled',
               'expected_event_id':stopped['event_id'],'reason':'重新启用'}))
    nid=await pending(s,iid)
    assert (await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})).status_code==409
    assert (await read(s))['shift_id']==s.new and await pending(s,iid)==nid
