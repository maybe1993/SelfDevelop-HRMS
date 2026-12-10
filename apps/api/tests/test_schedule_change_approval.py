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
from tests.rbac_client import patch_role, patch_user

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
    s.writer = await role_login(s, ['attendance:read', 'attendance:write','portal:access','attendance:schedule_approval_manage'], {})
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


@pytest_asyncio.fixture
async def schedule_request_db(change):
    """使用正常请求会话，并在当前异步测试循环释放连接池。"""
    from app.core import db
    from app.main import app

    previous = app.dependency_overrides.pop(db.get_session)
    try:
        yield change
    finally:
        app.dependency_overrides[db.get_session] = previous
        await db.dispose_engine()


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
    manager = s.writer
    proof = ok(await manager.get(f'{VERSIONS}/sources/{s.source}'))
    params = {'source_id':s.source,'expected_digest':proof['digest'],'employee_ids':[s.eid],
              'start_date':s.day,'end_date':s.day}
    assert (await manager.post(VERSIONS,json={**params,'employee_ids':[s.cd_people[1]]})).status_code >= 400
    version = ok(await manager.post(VERSIONS,json=params),201)
    assert not (await read(s))['schedule_change_approval_required']
    ok(await manager.post(f"{VERSIONS}/{version['id']}/action",json={'action':'enabled','expected_event_id':0,'reason':'明确启用'}))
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

@pytest.mark.asyncio
async def test_version_management_requires_company_scope_and_employee_cannot_change_schedule(change):
    s = change
    vid = await enable(s)
    [version] = ok(await s.writer.get(VERSIONS))
    assert version['id'] == vid
    choices_url = f'{VERSIONS}/employee-shift-options'
    assert not ok(await s.writer.get('/api/v1/auth/me'))['is_super']
    choices = ok(await s.writer.get(choices_url))
    assert {s.old, s.new} <= {item['id'] for item in choices}
    assert (await s.writer.get(f'{VERSIONS}/sources/{s.source}')).status_code == 200
    current = ok(await s.writer.get(f'{VERSIONS}/sources/{s.source}'))['digest']
    create = {'source_id':s.source, 'expected_digest':current, 'employee_ids':[s.eid],
              'start_date':s.day, 'end_date':s.day}
    action = {'action':'stopped','expected_event_id':version['event_id'],'reason':'核对权限'}
    for permissions, scope, can_submit in [
            (['attendance:read'], 'company', False),
            (['attendance:schedule_approval_manage'], 'company', False),
            (['attendance:read','attendance:write'], 'company', True),
            (['attendance:write','attendance:schedule_approval_manage'], 'dept', True),
            (['portal:access'], 'self', False),
            (['attendance:read','attendance:write'], 'dept', True)]:
        ok(await patch_role(s.a,s.rid,{'permission_codes':permissions,'data_scope_type':scope}))
        actor, response = await s.login()
        ok(response)
        assert not ok(await actor.get('/api/v1/auth/me'))['is_super']
        options = await actor.get(choices_url)
        assert options.status_code == (404 if 'attendance:schedule_approval_manage' in permissions
                                       and 'attendance:write' in permissions else 403), options.text
        for response in (await actor.get(VERSIONS), await actor.get(f'{VERSIONS}/sources/{s.source}'),
                         await actor.post(VERSIONS,json=create), await actor.post(f'{VERSIONS}/{vid}/action',json=action)):
            assert response.status_code in (403,404), response.text
        submitted = await actor.post(BASE+'/change-requests',json=payload(s))
        if can_submit:
            assert ok(submitted,201)['status']=='pending'
            if scope == 'dept':
                assert (await actor.post(BASE+'/change-requests',json={**payload(s),'employee_id':s.cd_people[1]})).status_code==404
        else:
            assert submitted.status_code==403
    assert ok(await s.a.get(VERSIONS))[0]['state']=='enabled'
    observer, response = await s.login(is_admin=True)
    ok(response)
    assert ok(await observer.get(choices_url)) == choices
    assert ok(await observer.get(VERSIONS)) == [version]


@pytest.mark.asyncio
async def test_reviewer_sees_frozen_step_fields_and_manager_only_the_target_department(change):
    s=change
    await enable(s)
    fields={key:{'mode':'readonly','required':False} for key in ('work_date','old_shift_name','new_shift_name')}
    fields['reason']={'mode':'hidden','required':False}
    definition={'nodes':[{'id':'review','type':'approval','name':'核对原班和新班',
        'approver_rule':{'type':'specified_user','user_ids':[s.uid]}, 'field_access':fields},
        {'id':'end','type':'end','name':'结束'}],'config':{'auto_pass_same_person':False}}
    ok(await s.a.put(f'/api/v1/flow/templates/{s.flow}',json={'definition':definition}))
    ok(await s.a.post(f'/api/v1/flow/templates/{s.flow}/publish',json={}))
    iid=ok(await s.a.post(BASE+'/change-requests',json=payload(s)),201)['instance_id']
    perms=['portal:access','flow:read','flow:manage_actions']
    policy={'flow:view_other_sensitive':{'approval':'visible'}}
    ok(await patch_role(s.a,s.rid,{'data_scope_type':'dept'}))
    reviewer=await role_login(s,perms,policy)
    [todo]=[r for r in ok(await reviewer.get('/api/v1/my/todo')) if r['instance_id']==iid]
    assert todo['can_act'] and todo['form']=={'work_date':s.day,'old_shift_name':'演示白班','new_shift_name':'演示夜班'}
    handling='/api/v1/flow/handling'
    details=ok(await reviewer.get(f'{handling}/{iid}'))
    assert details['id']==iid
    assert 'reason' not in details['pending_nodes'][0]['form']
    assert iid in {r['id'] for r in ok(await reviewer.get('/api/v1/flow/instances'))['items']}
    ok(await patch_user(s.a,s.uid,{'employee_id':s.cd_people[1]}))
    moved, response=await s.login()
    ok(response)
    assert iid not in {r['id'] for r in ok(await moved.get('/api/v1/flow/instances'))['items']}
    assert (await moved.get(f'{handling}/{iid}')).status_code==404


@pytest.mark.asyncio
async def test_submitter_history_follows_current_job_after_department_or_role_changes(change):
    s=change
    await enable(s)
    ok(await patch_role(s.a,s.rid,{'data_scope_type':'dept'}))
    supervisor, response=await s.login()
    ok(response)
    iid=ok(await supervisor.post(BASE+'/change-requests',json=payload(s)),201)['instance_id']
    def ids(value):
        return {i['instance_id'] for i in value}
    path='/api/v1/my/requests'
    assert iid in ids(ok(await supervisor.get(path)))
    assert ok(await supervisor.get(f'{path}/{iid}'))['form']['reason']=='生产安排调整'
    ok(await patch_user(s.a,s.uid,{'employee_id':s.cd_people[1]}))
    outside,response=await s.login()
    ok(response)
    assert iid not in ids(ok(await outside.get(path)))
    assert (await outside.get(f'{path}/{iid}')).status_code==404
    ok(await patch_user(s.a,s.uid,{'employee_id':s.eid}))
    employee=await role_login(s,['portal:access'],{})
    assert iid not in ids(ok(await employee.get(path)))
    assert (await employee.get(f'{path}/{iid}')).status_code==404
    async with s.factory() as db:
        assert (await db.get(FlowInstance,iid)).status=='pending'


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["block", "warn", "reduce"])
async def test_hour_limit_checks_proposed_shift_on_submit_and_rechecks_same_task_on_final_vote(schedule_request_db, mode):
    from app.models.schedule_week import ScheduleWeekEvent, ScheduleWeekVersion
    from app.services.schedule_week_rules import monday

    s = schedule_request_db
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200
    assert reader.cookies.get('session_id') != s.a.cookies.get('session_id')
    confirm = ok(await s.a.post(f'/api/v1/hr/employees/{s.eid}/lifecycle', json={
        'action': 'confirm', 'effective_date': (date.today() - timedelta(days=1)).isoformat(),
    }))
    assert confirm['status_after'] == 'active'
    await enable(s)
    shifts = []
    for hours in ((8, 5, 13) if mode == "reduce" else (10, 3, 13)):
        shift = ok(await s.a.post('/api/v1/attendance/shifts', json={
            'code': uuid4().hex[:12], 'name': f'演示{hours}小时班',
            'start_minute': 480, 'end_minute': 480 + hours * 60}), 201)
        shifts.append(shift['id'])
    s.shift_ids.extend(shifts)
    day = date.fromisoformat(s.day)
    start = monday(day)
    adjacent = start if start != day else start + timedelta(days=1)
    weekly = '/api/v1/attendance/settings/weekly-warning-versions'
    weekly_id = None
    try:
        async with s.factory() as db:
            source = await db.get(ScheduleCompliance, s.source)
            source.weekly_warn_hours = 12
            await db.commit()
        if mode == 'reduce':
            ok(await s.writer.post(BASE+'/assign', json={'items':[{
                'employee_id':s.eid, 'work_date':str(adjacent), 'shift_id':shifts[1]}]}))
        proof = ok(await s.a.get(f'{weekly}/sources/{s.source}'))
        version = ok(await s.a.post(weekly, json={
            'source_id':s.source, 'expected_digest':proof['digest'], 'employee_ids':[s.eid],
            'start_date':str(start), 'end_date':str(start + timedelta(days=6)), 'limit_action':'warn' if mode == 'warn' else 'block'}), 201)
        weekly_id = version['id']
        ok(await s.a.post(f'{weekly}/{weekly_id}/action', json={
            'action':'enabled', 'expected_event_id':0, 'reason':'启用工时上限'}))
        too_long_body = {**payload(s), 'new_shift_id':shifts[2]}
        too_long = await s.writer.post(BASE+'/change-requests', json=too_long_body)
        if mode != 'warn':
            assert too_long.status_code == 409 and too_long.json()['code'] == 'SCHEDULE_HOURS_LIMIT'
            async with s.factory() as db:
                key = f"schedule-change:{s.uid}:{too_long_body['request_id']}"
                assert await db.scalar(select(FlowInstance.id).where(FlowInstance.idempotency_key == key)) is None
        else:
            assert '超过 12.00 小时' in ok(too_long,201)['message']
        created = ok(await s.writer.post(BASE+'/change-requests', json={**payload(s), 'new_shift_id':shifts[0]}),201)
        iid = created['instance_id']
        nid = await pending(s,iid)
        assert (await read(s))['shift_id'] == s.old
        if mode == 'reduce':
            assert '仍超出 1 小时' in created['message']
            approved = ok(await s.a.post(f'/api/v1/my/todo/{nid}/act', json={'action':'approve'}))
            assert approved['status'] == 'approved' and '仍超出 1 小时' in approved['message']
            assert (await read(s))['shift_id'] == shifts[0]
            return
        ok(await s.writer.post(BASE+'/assign', json={'items':[{
            'employee_id':s.eid, 'work_date':str(adjacent), 'shift_id':shifts[1]}]}))
        blocked = await s.a.post(f'/api/v1/my/todo/{nid}/act', json={'action':'approve'})
        if mode == 'warn':
            assert '超过 12.00 小时' in ok(blocked)['message']
            assert (await read(s))['shift_id'] == shifts[0]
            return
        assert blocked.status_code == 409 and blocked.json()['code'] == 'SCHEDULE_HOURS_LIMIT'
        assert await pending(s,iid) == nid and (await read(s))['shift_id'] == s.old
        separate_read = ok(await reader.get(BASE, params={
            'employee_id': s.eid, 'start_date': s.day, 'end_date': s.day,
        }))
        assert separate_read['items'][0]['shift_id'] == s.old
        async with s.factory() as db:
            assert (await db.get(FlowInstance, iid)).status == 'pending'
            assert (await db.get(ScheduleChangeRequest, iid)).applied is False
            assert await db.scalar(select(FlowActionLog.id).where(
                FlowActionLog.instance_id == iid, FlowActionLog.action == 'approve')) is None
        ok(await s.writer.delete(BASE,params={'employee_id':s.eid,'start_date':str(adjacent),'end_date':str(adjacent)}))
        assert ok(await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}))['status']=='approved'
        assert (await read(s))['shift_id'] == shifts[0]
    finally:
        if weekly_id:
            async with s.factory() as db:
                await db.execute(delete(ScheduleWeekEvent).where(ScheduleWeekEvent.version_id == weekly_id))
                await db.execute(delete(ScheduleWeekVersion).where(ScheduleWeekVersion.id == weekly_id))
                await db.commit()
