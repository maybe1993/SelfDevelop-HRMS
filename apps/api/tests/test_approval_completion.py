"""审批完成事务与来源凭据，仅使用隔离数据库。"""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
import pytest
import pytest_asyncio
from sqlalchemy import select, func
from app.models.approval import FlowInstance, FlowNodeInstance, FlowTemplateVersion, ApprovalBusinessEffect, FlowActionLog, FlowTemplate
from app.models.attendance import LeaveRecord, LeaveQuota, LeaveType
from app.models.system import User
from app.services.permissions import Principal
from app.api.deps import get_current_principal
from app.main import app
from tests.test_request_contract import requests_sample, DETAILS, concurrent_requests
from tests.test_hs02_sessions import accounts
from tests.test_hs01_scope import sample
from tests.portal_cookie_fixtures import login_existing_portal_user

@pytest_asyncio.fixture
async def completion(requests_sample):
    s = requests_sample
    user = User(username=s.prefix, employee_id=s.people[0].id, password_hash='unused', status='active')
    s.db.add(user); await s.db.flush()
    uid=user.id;eid=s.people[0].id
    s.actor = uid
    override = lambda: Principal(s.actor, 'isolated', eid, frozenset({'portal:access'}), is_super=True, scopes=(('company', frozenset()),))
    app.dependency_overrides[get_current_principal] = override
    from tests.trusted_attendance_client import register_trusted_override
    register_trusted_override(s.client, override)
    s.user = user
    async def create(nodes=None, detail=None):
        version = (await s.db.execute(select(FlowTemplateVersion).join(FlowTemplate, FlowTemplate.id == FlowTemplateVersion.template_id).where(FlowTemplate.business_type == 'leave'))).scalar_one()
        version.definition = {'nodes': nodes if nodes is not None else [{'id':'review','type':'approval','approver_rule':{'type':'specified_user','user_ids':[uid]}},{'id':'end','type':'end'}], 'config':{'auto_pass_same_person':False, 'auto_pass_approved':False}}
        await s.db.flush()
        body=s.body()
        if detail: body['detail'].update(detail)
        r=await s.client.post('/api/v1/my/requests', json=body)
        return r, body
    s.create=create
    await login_existing_portal_user(s,user,actor_id=s.actor,employee_id=eid)
    yield s

async def act(s, iid, action='approve'):
    node=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid, FlowNodeInstance.status=='pending').order_by(FlowNodeInstance.id.desc()))).scalars().first()
    return await s.client.post(f'/api/v1/my/todo/{node.id}/act', json={'action':action})

@pytest.mark.asyncio
async def test_final_approval_and_repeat_service_write_once(completion):
    from app.services.approval_completion import complete_leave
    s=completion
    lt=(await s.db.execute(select(LeaveType).where(LeaveType.key=='personal'))).scalar_one();lt.min_unit='half';await s.db.flush()
    r,b=await s.create(detail={'start_time':'13:00','end_time':'17:00','days':'0.50','note':'下午请假'})
    iid=r.json()['instance_id'];assert r.json()['status']=='pending'
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()
    done=await act(s,iid);assert done.status_code==200 and done.json()['status']=='approved',done.text
    inst=await s.db.get(FlowInstance,iid)
    for _ in range(2): await complete_leave(s.db, inst)
    await s.db.flush()
    rows=(await s.db.execute(select(LeaveRecord))).scalars().all();assert len(rows)==1
    row=rows[0];assert (row.employee_id,row.start_minute,row.end_minute,row.leave_days,row.reason,row.approval_instance_id)==(s.people[0].id,780,1020,Decimal('.50'),'下午请假',iid)
    effect=await s.db.get(ApprovalBusinessEffect,iid);assert effect.leave_record_id==row.id and effect.source_id==inst.form_snapshot['_request']['source_id']
    node=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid))).scalars().first()
    again=await s.client.post(f'/api/v1/my/todo/{node.id}/act',json={'action':'approve'});assert again.status_code==404

@pytest.mark.asyncio
@pytest.mark.parametrize('nodes', [[], [{'id':'end','type':'end'}], [{'id':'auto','type':'approval','approver_rule':{'type':'specified_user','user_ids':[]},'empty_action':'auto_skip'}]])
async def test_immediate_completion_paths(completion,nodes):
    s=completion;r,b=await s.create(nodes);assert r.status_code==201 and r.json()['status']=='approved',r.text
    assert (await s.db.execute(select(func.count(LeaveRecord.id)))).scalar_one()==1
    retry=await s.client.post('/api/v1/my/requests',json=b);assert retry.json()['idempotent']
    assert (await s.db.execute(select(func.count(LeaveRecord.id)))).scalar_one()==1

@pytest.mark.asyncio
async def test_auto_same_person_completion(completion):
    s=completion;r,b=await s.create();iid=r.json()['instance_id'];inst=await s.db.get(FlowInstance,iid)
    await act(s,iid,'reject');inst=await s.db.get(FlowInstance,iid);inst.reject_strategy='to_applicant'
    ver=await s.db.get(FlowTemplateVersion,inst.template_version_id);definition=deepcopy(ver.definition);definition['config']['auto_pass_same_person']=True;ver.definition=definition;await s.db.commit()
    r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={'detail':{'end_date':'2026-11-03','days':2}})
    assert r.status_code==200 and r.json()['status']=='approved',r.text
    row=(await s.db.execute(select(LeaveRecord))).scalar_one();assert row.leave_days==2 and row.end_date.isoformat()=='2026-11-03'

@pytest.mark.asyncio
@pytest.mark.parametrize('strategy',['to_applicant','to_previous'])
async def test_rejection_resubmit_round_does_not_use_old_votes(completion,strategy):
    s=completion;r,b=await s.create();iid=r.json()['instance_id'];await act(s,iid,'reject')
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()
    inst=await s.db.get(FlowInstance,iid);inst.reject_strategy=strategy;await s.db.commit()
    r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={});assert r.status_code==200,r.text
    done=await act(s,iid);assert done.status_code==200 and done.json()['status']=='approved',done.text
    assert (await s.db.execute(select(func.count(LeaveRecord.id)))).scalar_one()==1

@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['quota','config','identity','source','content','legacy'])
async def test_completion_failure_rolls_back_vote_status_and_business(completion,failure):
    s=completion;r,b=await s.create(detail=None);iid=r.json()['instance_id'];inst=await s.db.get(FlowInstance,iid)
    if failure=='quota':s.db.add(LeaveQuota(employee_id=s.people[0].id,leave_type='personal',year=2026,granted_days=20,used_days=0))
    if failure=='config':
        lt=(await s.db.execute(select(LeaveType).where(LeaveType.key=='personal'))).scalar_one();lt.require_proof=True
    if failure=='identity':s.user.employee_id=s.people[1].id
    if failure in ('source','content'):
        f=deepcopy(inst.form_snapshot)
        if failure=='source':f['_request']['source_id']='bad'
        else:f['days']='3'
        inst.form_snapshot=f
    if failure=='legacy':inst.idempotency_key='old:'+s.prefix
    await s.db.commit()
    node=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid))).scalar_one();nid=node.id
    done=await act(s,iid);assert done.status_code==409,done.text
    inst=await s.db.get(FlowInstance,iid);node=await s.db.get(FlowNodeInstance,nid)
    assert inst.status=='pending' and inst.finished_at is None and inst.action_count==0 and node.status=='pending' and node.approved_count==0
    assert (await s.db.execute(select(func.count(FlowActionLog.id)).where(FlowActionLog.instance_id==iid,FlowActionLog.action=='approve'))).scalar_one()==0
    assert (await s.db.execute(select(func.count(LeaveRecord.id)))).scalar_one()==0
    assert await s.db.get(ApprovalBusinessEffect,iid) is None

@pytest.mark.asyncio
async def test_storage_failure_rolls_back_entire_request(completion,monkeypatch):
    import app.services.approval_completion as service
    s=completion;r,b=await s.create();iid=r.json()['instance_id'];original=service.complete_leave
    async def broken(db,inst):
        await original(db,inst)
        raise service.CompletionError('隔离故障注入：写入后失败')
    monkeypatch.setattr(service,'complete_leave',broken)
    r=await act(s,iid);assert r.status_code==409
    from app.models.attendance import AttendanceChange
    assert (await s.db.execute(select(func.count(AttendanceChange.id)))).scalar_one()==0
    inst=await s.db.get(FlowInstance,iid);assert inst.status=='pending' and inst.action_count==0
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()
    assert await s.db.get(ApprovalBusinessEffect,iid) is None

@pytest.mark.asyncio
async def test_parallel_other_pending_prevents_early_business_completion(completion):
    s=completion;r,b=await s.create();iid=r.json()['instance_id']
    s.db.add(FlowNodeInstance(instance_id=iid,node_key='other',node_type='approval',assignee_id=s.user.id,name='并行待办',dedup_key=f'{iid}:other:{s.user.id}:0'))
    await s.db.commit()
    node=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid,FlowNodeInstance.node_key=='review'))).scalar_one()
    r=await s.client.post(f'/api/v1/my/todo/{node.id}/act',json={'action':'approve'})
    assert r.status_code==200 and r.json()['status']=='pending'
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()

@pytest.mark.asyncio
async def test_concurrent_last_approval_only_writes_once(concurrent_requests):
    import asyncio
    from uuid import uuid4
    s=concurrent_requests;employee,_=await s.login();a,_=await s.login(is_admin=True);b,_=await s.login(is_admin=True)
    r=await employee.post('/api/v1/my/requests',json={'request_type':'leave','title':'并发最终批准','request_id':str(uuid4()),'detail':DETAILS['leave']})
    iid=r.json()['instance_id']
    async with s.factory() as db:
        node=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid))).scalar_one();nid=node.id
    responses=await asyncio.gather(*[c.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}) for c in (a,b)])
    assert sorted(r.status_code for r in responses)==[200,404],[r.text for r in responses]
    async with s.factory() as db:
        assert (await db.execute(select(func.count(LeaveRecord.id)).where(LeaveRecord.approval_instance_id==iid))).scalar_one()==1
        assert await db.get(ApprovalBusinessEffect,iid) is not None
        inst=await db.get(FlowInstance,iid);assert inst.status=='approved' and inst.action_count==1

@pytest.mark.asyncio
async def test_unexpected_storage_error_rolls_back_with_real_session(concurrent_requests,monkeypatch):
    from uuid import uuid4
    from sqlalchemy.exc import IntegrityError
    import app.services.approval_completion as service
    s=concurrent_requests;employee,_=await s.login();admin,_=await s.login(is_admin=True)
    r=await employee.post('/api/v1/my/requests',json={'request_type':'leave','title':'隔离落库故障','request_id':str(uuid4()),'detail':DETAILS['leave']});iid=r.json()['instance_id']
    async with s.factory() as db:
        node=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid))).scalar_one();nid=node.id
    original=service.complete_leave
    async def broken(db,inst):
        await original(db,inst)
        raise IntegrityError('isolated injected storage failure',{},Exception('isolated'))
    monkeypatch.setattr(service,'complete_leave',broken)
    with pytest.raises(IntegrityError):
        await admin.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})
    async with s.factory() as db:
        inst=await db.get(FlowInstance,iid);node=await db.get(FlowNodeInstance,nid)
        assert inst.status=='pending' and node.status=='pending' and inst.action_count==0
        assert not (await db.execute(select(LeaveRecord.id).where(LeaveRecord.approval_instance_id==iid))).first()
        assert await db.get(ApprovalBusinessEffect,iid) is None

@pytest.mark.asyncio
@pytest.mark.parametrize('change',['inactive','public','quota_mode','min_minutes','step_minutes','gender','limit'])
async def test_configured_restrictions_block_completion(completion,change):
    s=completion;r,b=await s.create();iid=r.json()['instance_id']
    lt=(await s.db.execute(select(LeaveType).where(LeaveType.key=='personal'))).scalar_one()
    values={'inactive':('status','inactive'),'public':('is_public_rest',True),'quota_mode':('quota_mode','annual'),'min_minutes':('min_minutes',600),'step_minutes':('step_minutes',17),'gender':('gender_limit','male'),'limit':('max_continuous_days',Decimal('.5'))}
    key,value=values[change];setattr(lt,key,value);await s.db.commit()
    r=await act(s,iid);assert r.status_code==409,r.text
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()

@pytest.mark.asyncio
async def test_approved_historical_record_is_not_backfilled(completion):
    from app.services.approval_completion import complete_leave,CompletionError
    s=completion;r,b=await s.create();inst=await s.db.get(FlowInstance,r.json()['instance_id']);inst.status='approved';await s.db.commit()
    with pytest.raises(CompletionError,match='历史已通过'):await complete_leave(s.db,inst)
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()

@pytest.mark.asyncio
async def test_all_quorum_waits_and_prevents_withdraw_after_first_vote(completion):
    s=completion
    # 原999并无对应账号；只更正第二位审批人的准备ID，原会签业务断言保持。
    second=User(username=s.prefix+'-quorum-reviewer',employee_id=s.people[0].id,password_hash='unused',status='active')
    s.db.add(second);await s.db.flush()
    r,b=await s.create([{'id':'review','type':'approval','need_all_or':'all','approver_rule':{'type':'specified_user','user_ids':[s.user.id,second.id]}},{'id':'end','type':'end'}])
    iid=r.json()['instance_id']
    node=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid,FlowNodeInstance.assignee_id==s.user.id))).scalar_one()
    r=await s.client.post(f'/api/v1/my/todo/{node.id}/act',json={'action':'approve'})
    assert r.status_code==200 and r.json()['status']=='pending'
    assert not (await s.db.execute(select(LeaveRecord))).scalars().all()
    r=await s.client.post(f'/api/v1/my/requests/{iid}/withdraw',json={});assert r.status_code==404
    s.actor=second.id
    await login_existing_portal_user(s,second,actor_id=s.actor,employee_id=s.people[0].id)
    r=await act(s,iid);assert r.status_code==200 and r.json()['status']=='approved',r.text
    assert (await s.db.execute(select(func.count(LeaveRecord.id)))).scalar_one()==1
