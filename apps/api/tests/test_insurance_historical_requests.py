"""旧参保单只作历史查阅，员工及原审批人都不能再办理。"""
import pytest
from tests.test_approval_field_visibility import approval_state, historical_request, protected_workflow  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_legacy_insurance_application_is_readable_without_any_remaining_write_actions(approval_state):
    s=approval_state
    iid,nid=await historical_request(s, 'si_change', {
        'title': '历史参保核对', 'declared_base': '5000', 'note': '合成参保核对'})
    original=await protected_workflow(s,iid)
    me=await s.a.get(f'/api/v1/my/requests/{iid}')
    assert me.status_code==200 and me.json()['form']['declared_base']=='5000'
    s.worker=await role_login(s,['portal:access','flow:read','flow:write'],{
        'insurance:view_base':{'approval':'visible'}})
    listing=await s.worker.get('/api/v1/my/todo')
    assert listing.status_code==200
    item=next(row for row in listing.json() if row['instance_id']==iid)
    assert not item['can_act'] and item['form']['declared_base']=='5000'
    for action in ('approve','reject'):
        assert (await s.worker.post(f'/api/v1/my/todo/{nid}/act',json={'action':action})).status_code==403
    for action in ('withdraw','urge','resubmit'):
        assert (await s.a.post(f'/api/v1/my/requests/{iid}/{action}',json={})).status_code==403
    assert (await s.a.post(f'/api/v1/flow/instances/{iid}/terminate',json={'reason':'测试旧记录只读'})).status_code==404
    assert await protected_workflow(s,iid)==original
