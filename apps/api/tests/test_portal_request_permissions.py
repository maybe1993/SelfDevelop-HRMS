"""员工中心撤回、催办的角色检查；仅服务器隔离合成资料。"""
from copy import deepcopy
from dataclasses import replace
import json
import pytest
from sqlalchemy import text
from app.main import app
from app.api.deps import get_current_principal
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample


async def protected_state(db):
    result={}
    for name in ('flow_instance','flow_node_instance','flow_action_log','leave_quota','leave_usage'):
        rows=(await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars().all()
        result[name]=sorted(rows,key=lambda value:json.dumps(value,sort_keys=True))
    return deepcopy(result)


async def own_request(s):
    response=await s.client.post('/api/v1/my/requests',json=s.body('leave'))
    assert response.status_code==201,response.text
    return response.json()['instance_id']


@pytest.mark.asyncio
@pytest.mark.parametrize('action',['withdraw','urge'])
@pytest.mark.parametrize('permissions,linked',[(frozenset(),True),(frozenset({'payroll:read'}),True),(frozenset({'portal:access'}),False)])
async def test_requests_deny_without_portal_or_employee(requests_sample,action,permissions,linked):
    s=requests_sample;iid=await own_request(s);before=await protected_state(s.db)
    principal=app.dependency_overrides[get_current_principal]()
    principal=replace(principal,permission_codes=permissions,employee_id=principal.employee_id if linked else None)
    app.dependency_overrides[get_current_principal]=lambda:principal
    response=await s.client.post(f'/api/v1/my/requests/{iid}/{action}',json={'comment':'仅合成权限核对'})
    assert response.status_code==403,response.text
    assert response.json()['permission']=='portal:access'
    assert await protected_state(s.db)==before


@pytest.mark.asyncio
@pytest.mark.parametrize('action',['withdraw','urge'])
async def test_portal_employee_keeps_own_request_actions(requests_sample,action):
    s=requests_sample;iid=await own_request(s)
    principal=replace(app.dependency_overrides[get_current_principal](),permission_codes=frozenset({'portal:access'}))
    app.dependency_overrides[get_current_principal]=lambda:principal
    response=await s.client.post(f'/api/v1/my/requests/{iid}/{action}',json={'comment':'本人正常处理'})
    assert response.status_code==200,response.text
    state=await protected_state(s.db)
    row=next(r for r in state['flow_instance'] if r['id']==iid)
    assert row['status']==('withdrawn' if action=='withdraw' else 'pending')
    assert any(r['instance_id']==iid and r['action']==action for r in state['flow_action_log'])


@pytest.mark.asyncio
@pytest.mark.parametrize('action',['withdraw','urge'])
async def test_portal_permission_never_allows_other_users_request(requests_sample,action):
    s=requests_sample;iid=await own_request(s);before=await protected_state(s.db)
    original=app.dependency_overrides[get_current_principal]()
    principal=replace(original,user_id=original.user_id+1000000,permission_codes=frozenset({'portal:access'}))
    app.dependency_overrides[get_current_principal]=lambda:principal
    response=await s.client.post(f'/api/v1/my/requests/{iid}/{action}',json={})
    assert response.status_code==404,response.text
    assert await protected_state(s.db)==before
