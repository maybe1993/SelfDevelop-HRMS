"""请假操作提示遵循已有审批来源与权限，不改变取消和额度算法。"""
import pytest
from sqlalchemy import select
from app.models.attendance import LeaveRecord
from app.services.permissions import Principal
from app.api.deps import get_current_principal
from app.main import app
from tests.test_approval_completion import completion, act
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample
from tests.test_hs02_sessions import accounts

async def listed(s, rid):
    r=await s.client.get('/api/v1/attendance/leaves');assert r.status_code==200,r.text
    return next(x for x in r.json()['items'] if x['id']==rid)

@pytest.mark.asyncio
async def test_approved_source_cancel_requires_new_request_and_keeps_guard(completion):
    s=completion;r,_=await s.create();assert r.status_code==201,r.text
    done=await act(s,r.json()['instance_id']);assert done.status_code==200,done.text
    row=await s.db.scalar(select(LeaveRecord));rid=row.id
    assert (await listed(s,rid))['allowed_actions']==['cancelled']
    assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'cancelled'})).status_code==200
    info=await listed(s,rid);assert info['allowed_actions']==[] and info['requires_new_request']
    denied=await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'approved'});assert denied.status_code==404 and '重新发起' in denied.text
    assert (await listed(s,rid))==info

@pytest.mark.asyncio
async def test_manual_cancel_retains_restore_and_readonly_has_no_actions(completion):
    s=completion;created,body=await s.create()
    # 撤回待批申请，沿同一合成排班核对手工记录，避免重复占用。
    iid=created.json()['instance_id']
    assert (await s.client.post(f'/api/v1/my/requests/{iid}/withdraw',json={})).status_code==200
    d=body['detail'];r=await s.client.post('/api/v1/attendance/leaves',json=dict(employee_id=s.people[0].id,leave_type='personal',start_date=d['start_date'],end_date=d['end_date'],leave_days=1));assert r.status_code==201,r.text;rid=r.json()['id']
    assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'cancelled'})).status_code==200
    info=await listed(s,rid);assert info['allowed_actions']==['approved'] and not info['requires_new_request']
    actor=s.actor;eid=s.people[0].id
    app.dependency_overrides[get_current_principal]=lambda:Principal(actor,'read-only',eid,frozenset({'leave:read'}),scopes=(('self',frozenset()),))
    assert (await listed(s,rid))['allowed_actions']==[]
    assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'approved'})).status_code==403
    manager_override=lambda:Principal(actor,'manager',eid,frozenset(),is_super=True,scopes=(('company',frozenset()),))
    app.dependency_overrides[get_current_principal]=manager_override
    from tests.trusted_attendance_client import register_trusted_override
    register_trusted_override(s.client,manager_override)
    assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'approved'})).status_code==200
    assert (await listed(s,rid))['allowed_actions']==['cancelled']
