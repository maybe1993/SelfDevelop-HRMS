from tests.rbac_client import patch_role, patch_user
"""审批内容权限；只核对显示和审批状态，不代表薪资调整业务写回完成。"""
from copy import deepcopy
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select, delete
from app.models.approval import FlowInstance, FlowNodeInstance, FlowActionLog, FlowCC, FlowTemplate, FlowTemplateVersion, ApprovalBusinessEffect
from app.models.system import User, Employee
from app.models.hr import LifecycleEvent, PersonnelProfile
from app.services.approval_visibility import approval_row_view
from app.services.field_visibility import legacy_policy, policy_pairs
from app.services.permissions import Principal
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login


def actor(policy):
    return Principal(user_id=2,username='合成审批角色',employee_id=None,
        permission_codes=frozenset({'portal:access','flow:read','flow:write'}),field_visibility=policy_pairs(policy))


def assigned_view(row, principal):
    return approval_row_view(row,principal,assigned=True)


def test_nested_known_and_unknown_approval_fields_do_not_escape_display_rules():
    raw = {'business_type':'salary_adjust','title':'合成工资标题',
        'form':{'title':'合成工资标题','applicant_name':'合成人员','new_salary':'0',
                'phone':'13812348000','details':{'bank_account':'6222000011112222333'},
                'parameters':{'custom_private':{'id_card':'310101199001011234'}},
                '_definition':{'amount':'99'}}}
    original = deepcopy(raw)
    result = assigned_view(raw,actor({'payroll:view_amount':{'approval':'visible'},
        'employee:view_contact':{'approval':'masked'},'employee:view_bank':{'approval':'masked'}}))
    assert raw == original and result['form']['new_salary'] == '0'
    assert result['form']['phone'] == '138****8000'
    assert result['form']['details']['bank_account'] == '622200********2333'
    assert result['form']['parameters'] == {'hidden_field_1':'***'}
    assert result['form']['_definition'] == '***' and not result['can_act']
    empty = assigned_view(raw,actor({}))
    assert empty['title'] == empty['form']['new_salary'] == '***'
    assert empty['form']['applicant_name'] == '合成人员'
    assert not empty['can_act'] and not empty['can_terminate']
    full = assigned_view(raw,actor(legacy_policy(['portal:access'])))
    assert full['form'] == raw['form'] and full['can_act'] and not full['can_terminate']
    management=approval_row_view(raw,actor(legacy_policy(['portal:access'])))
    assert not management['can_act'] and management['can_terminate']


def test_unknown_field_names_cannot_expose_personal_values_either():
    import json
    secret='6222000011112222333'
    raw={'business_type':'salary_adjust','form':{'title':'合成申请',secret:'旧字段',
        '_private_'+secret:'旧处理信息'}}
    result=assigned_view(raw,actor({}))
    assert secret not in json.dumps(result,ensure_ascii=False)
    assert result['form']['hidden_field_1']=='***' and not result['can_act']
    assert secret in assigned_view(raw,actor(legacy_policy(['portal:access'])))['form']


def test_structured_values_and_scalar_lists_do_not_hide_under_public_or_note_fields():
    import json
    raw = {'business_type':'regular','form':{'title':'合成转正','note':{'new_salary':'99'},
        'applicant_name':{'bank_account':'6222000011112222333'},'payload':[12,34]},
        'applicant_name':{'bank_account':'6222000011112222333'}}
    view = assigned_view(raw,actor({'flow:view_other_sensitive':{'approval':'visible'}}))
    assert view['form']['note']['new_salary'] == '***'
    assert view['form']['applicant_name']['bank_account'] == '***'
    assert view['form']['payload'] == ['***','***'] and not view['can_act']
    assert '6222000011112222333' not in json.dumps(view)


def test_visible_business_content_can_be_reviewed_while_contact_information_stays_hidden():
    raw = {'business_type':'salary_adjust','form':{'title':'合成调薪','new_salary':'9600','phone':'13812348000'}}
    view = assigned_view(raw,actor({'payroll:view_amount':{'approval':'visible'}}))
    assert view['can_act'] and view['content_hidden'] and view['form']['phone'] == '***'
    assert view['form']['new_salary'] == '9600'
    makeup = assigned_view({'business_type':'makeup','form':{'title':'合成更正卡','correct_existing':True,
        '_makeup_target':{'original_minute':1080,'original_hash':'内部依据'}}},
        actor({'flow:view_other_sensitive':{'approval':'visible'}}))
    assert makeup['form']['_makeup_target'] == {'original_minute':1080} and makeup['can_act']


@pytest_asyncio.fixture
async def approval_state(accounts):
    s = accounts;s.a, response = await s.login(is_admin=True);assert response.status_code == 200
    eids=[];templates=[]
    try:
        for uid in [s.aid,s.uid]:
            response = await s.a.post('/api/v1/hr/employees',json={'employee_no':'AF'+uuid4().hex[:12],
                'name':'合成审批人员','hire_date':'2026-01-01'})
            assert response.status_code == 201
            eid=response.json()['id'];eids.append(eid)
            assert (await patch_user(s.a, uid, {'employee_id':eid})).status_code == 200
            if uid == s.aid:
                s.a, response = await s.login(is_admin=True);assert response.status_code == 200
        s.worker = await role_login(s,['portal:access','flow:read','flow:write'],{})
        definition={'nodes':[
            {'id':'review','name':'经办审核','type':'approval','approver_rule':{'type':'specified_user','user_ids':[s.uid]}},
            {'id':'end','name':'结束','type':'end'}],'config':{'auto_pass_same_person':False,'auto_pass_approved':False}}
        for kind in ['salary_adjust','si_change','regular']:
            response=await s.a.post('/api/v1/flow/templates',json={'business_type':kind,
                'name':'合成字段权限'+kind,'definition':definition})
            assert response.status_code == 201
            tid=response.json()['id'];templates.append(tid)
            assert (await s.a.post(f'/api/v1/flow/templates/{tid}/publish', json={})).status_code == 200
        async def create(kind='salary_adjust',detail=None,client=None):
            response=await (client or s.a).post('/api/v1/my/requests',json={'request_type':kind,
                'title':'合成金额核对9600','detail':detail or {'new_salary':'9600','phone':'13812348000','note':'合成核对说明'},
                'request_id':str(uuid4())})
            assert response.status_code == 201 and response.json()['status'] == 'pending'
            iid=response.json()['instance_id']
            async with s.factory() as db:
                nid=await db.scalar(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id==iid,
                    FlowNodeInstance.assignee_id==s.uid,FlowNodeInstance.status=='pending'))
            assert nid is not None
            return iid,nid
        s.create = create
        yield s
    finally:
        async with s.factory() as db:
            versions=select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id.in_(templates))
            instances=select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
            for model in [FlowActionLog,FlowCC,ApprovalBusinessEffect,FlowNodeInstance]:
                await db.execute(delete(model).where(model.instance_id.in_(instances)))
            await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id.in_(versions)))
            for row in (await db.scalars(select(FlowTemplate).where(FlowTemplate.id.in_(templates)))).all():
                row.current_version_id=None
            await db.flush()
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id.in_(templates)))
            await db.execute(delete(FlowTemplate).where(FlowTemplate.id.in_(templates)))
            for uid in [s.aid,s.uid]:
                row=await db.get(User,uid);row.employee_id=None
            await db.flush()
            await db.execute(delete(PersonnelProfile).where(PersonnelProfile.employee_id.in_(eids)))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(eids)))
            await db.execute(delete(Employee).where(Employee.id.in_(eids)));await db.commit()


async def old_insurance_request(s):
    """只建立旧版已经存在的申请，不通过现行员工入口再造新参保单。"""
    async with s.factory() as db:
        template = await db.scalar(select(FlowTemplate).where(FlowTemplate.business_type=='si_change'))
        owner = await db.get(User, s.aid)
        key = 'legacy-si-' + uuid4().hex
        instance = FlowInstance(business_type='si_change', business_id=key,
            template_version_id=template.current_version_id, applicant_id=owner.id, status='pending',
            current_node_key='review', idempotency_key=key,
            form_snapshot={'applicant_employee_id':owner.employee_id, 'title':'历史参保核对',
                           'declared_base':'5000', 'note':'合成参保核对'})
        db.add(instance)
        await db.flush()
        node = FlowNodeInstance(instance_id=instance.id, node_key='review',node_type='approval',
            name='旧参保待办',assignee_id=s.uid,status='pending',dedup_key=key+':0')
        db.add(node)
        await db.flush()
        ids = (instance.id,node.id)
        await db.commit()
        return ids


async def protected_workflow(s,iid):
    async with s.factory() as db:
        result={}
        for model in [FlowInstance,FlowNodeInstance,FlowActionLog,ApprovalBusinessEffect]:
            predicate=model.id==iid if model is FlowInstance else model.instance_id==iid
            rows=(await db.scalars(select(model).where(predicate).order_by(*model.__table__.primary_key.columns))).all()
            result[model.__tablename__]=[{col.name:deepcopy(getattr(row,col.name)) for col in model.__table__.columns} for row in rows]
        return result


@pytest.mark.asyncio
async def test_normal_reviewer_hidden_title_form_and_actions_then_grant_without_management_expansion(approval_state):
    s=approval_state;iid,nid=await s.create();before=await protected_workflow(s,iid)
    todo=next(row for row in (await s.worker.get('/api/v1/my/todo')).json() if row['instance_id']==iid)
    assert todo['form']['title'] == todo['form']['new_salary'] == '***' and not todo['can_act']
    management=(await s.worker.get('/api/v1/flow/instances')).json()
    row=next(row for row in management['items'] if row['id']==iid)
    assert row['title'] == row['form']['new_salary'] == '***' and not row['can_terminate']
    for action in ['approve','reject']:
        response=await s.worker.post(f'/api/v1/my/todo/{nid}/act',json={'action':action})
        assert response.status_code == 403
        assert await protected_workflow(s,iid) == before
    assert (await s.worker.post(f'/api/v1/flow/instances/{iid}/terminate',json={'reason':'合成终止'})).status_code == 403
    assert await protected_workflow(s,iid) == before
    old=s.worker
    s.worker=await role_login(s,['portal:access','flow:read','flow:write'],{'payroll:view_amount':{'approval':'visible'}})
    assert (await old.get('/api/v1/my/todo')).status_code == 401
    todo=next(row for row in (await s.worker.get('/api/v1/my/todo')).json() if row['instance_id']==iid)
    assert todo['can_act'] and todo['form']['new_salary']=='9600' and todo['form']['phone']=='***'
    rows=(await s.worker.get('/api/v1/flow/instances')).json()['items']
    management=next(row for row in rows if row['id']==iid)
    assert not management['can_act'] and management['can_terminate']
    assert (await s.worker.get('/api/v1/payroll/tasks')).status_code == 403
    assert (await s.worker.get(f'/api/v1/my/requests/{iid}')).status_code == 404
    # 查看许可不扩大管理端的员工范围；已明确指派的待办仍按原审批入口核对。
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'self'})).status_code==200
    s.worker,response=await s.login();assert response.status_code==200
    assert iid not in {row['id'] for row in (await s.worker.get('/api/v1/flow/instances')).json()['items']}
    assert (await s.worker.post(f'/api/v1/flow/instances/{iid}/terminate',json={'reason':'范围外'})).status_code==404
    assert any(row['instance_id']==iid and row['can_act'] for row in (await s.worker.get('/api/v1/my/todo')).json())
    assert (await s.worker.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})).status_code == 200
    async with s.factory() as db:
        assert (await db.get(FlowInstance,iid)).status=='approved'


@pytest.mark.asyncio
async def test_unknown_legacy_fields_wait_for_explicit_complete_visibility_and_si_is_separate(approval_state):
    s=approval_state
    s.worker=await role_login(s,['portal:access','flow:read'],{'payroll:view_amount':{'approval':'visible'}})
    iid,nid=await s.create(detail={'new_salary':'9600','custom_legacy':{'id_card':'310101199001011234'}})
    before=await protected_workflow(s,iid)
    todo=next(row for row in (await s.worker.get('/api/v1/my/todo')).json() if row['instance_id']==iid)
    assert 'custom_legacy' not in todo['form'] and todo['form']['hidden_field_1']=='***' and not todo['can_act']
    assert (await s.worker.post(f'/api/v1/my/todo/{nid}/act',json={'action':'reject'})).status_code==403
    assert await protected_workflow(s,iid)==before
    siid,_=await old_insurance_request(s)
    todo=next(row for row in (await s.worker.get('/api/v1/my/todo')).json() if row['instance_id']==siid)
    assert todo['form']['declared_base']=='***' and not todo['can_act']
    s.worker=await role_login(s,['portal:access','flow:read'],legacy_policy(['portal:access']))
    todo=next(row for row in (await s.worker.get('/api/v1/my/todo')).json() if row['instance_id']==iid)
    assert todo['form']['custom_legacy']['id_card']=='310101199001011234' and todo['can_act']


@pytest.mark.asyncio
async def test_own_request_stays_readable_with_empty_display_settings(approval_state):
    s=approval_state;iid,_=await s.create(client=s.worker)
    own=(await s.worker.get(f'/api/v1/my/requests/{iid}')).json()
    assert own['form']['new_salary']=='9600' and own['form']['phone']=='13812348000'
    todo=next(row for row in (await s.worker.get('/api/v1/my/todo')).json() if row['instance_id']==iid)
    assert todo['form']['new_salary']=='***' and not todo['can_act']


@pytest.mark.asyncio
async def test_malformed_old_form_does_not_break_lists_or_tell_user_to_change_permissions(approval_state):
    s=approval_state;iid,nid=await s.create()
    async with s.factory() as db:
        row=await db.get(FlowInstance,iid);row.form_snapshot='old malformed form';await db.commit()
    s.worker=await role_login(s,['portal:access','flow:read','flow:write'],legacy_policy(['portal:access']))
    before=await protected_workflow(s,iid)
    response=await s.worker.get('/api/v1/my/todo');assert response.status_code==200
    todo=next(row for row in response.json() if row['instance_id']==iid)
    assert todo['form']=={} and not todo['can_act'] and '核对原单' in todo['review_message']
    response=await s.worker.get('/api/v1/flow/instances');assert response.status_code==200
    assert next(row for row in response.json()['items'] if row['id']==iid)['form']=={}
    response=await s.worker.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})
    assert response.status_code==404 and '核对原单' in response.json()['message']
    assert await protected_workflow(s,iid)==before
