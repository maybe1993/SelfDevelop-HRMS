"""培训新申请名称和历史显示的正常角色检查；仅服务器隔离库。"""
import secrets

import pytest
from sqlalchemy import select

from app.models.system import User
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.training_approval_fixtures import training_flow_case, flow_state, protected_state, same  # noqa: F401
from tests.test_training_approval_flow import create, act, legacy_pending


async def todo(s, iid):
    response = await s.tf_reviewer.get('/api/v1/my/todo')
    assert response.status_code == 200
    return next(row for row in response.json() if row['instance_id'] == iid)


@pytest.mark.asyncio
async def test_new_plan_name_is_captured_on_server_and_preserved_after_normal_plan_rename(training_flow_case):
    s = training_flow_case
    original = await protected_state(s)
    made, _ = await create(s); iid = made.json()['instance_id']
    first = await todo(s, iid)
    assert first['form']['training_plan_name'] == '培训审批流程合成计划0' and first['can_act']
    own = await s.tf_worker.get(f'/api/v1/my/requests/{iid}')
    assert own.status_code == 200 and own.json()['form']['training_plan_name'] == first['form']['training_plan_name']
    assert '_training_plan' not in own.json()['form']
    renamed = await s.admin.put(f'/api/v1/training/plans/{s.tf_plans[0]}', json={'title': '后来更名的培训计划'})
    assert renamed.status_code == 200
    before_read = await flow_state(s)
    assert (await todo(s, iid))['form']['training_plan_name'] == '培训审批流程合成计划0'
    same(await flow_state(s), before_read)
    assert (await act(s, iid)).status_code == 200
    own = await s.tf_worker.get(f'/api/v1/my/requests/{iid}')
    assert own.status_code == 200 and own.json()['form']['training_plan_name'] == '培训审批流程合成计划0'
    history = await s.tf_reviewer.get('/api/v1/flow/instances', params={'business_type': 'training', 'page_size': 50})
    assert history.status_code == 200
    historical = next(row for row in history.json()['items'] if row['id'] == iid)
    assert historical['form']['training_plan_name'] == '培训审批流程合成计划0'
    same(await protected_state(s), original)


@pytest.mark.asyncio
@pytest.mark.parametrize('visible', [True, False], ids=['assigned-self-scope', 'approval-content-hidden'])
async def test_assigned_reviewer_name_uses_existing_content_permission_without_expanding_employee_scope(training_flow_case, visible):
    s = training_flow_case
    original = await protected_state(s)
    changed = await patch_role(s.admin, s.tf_reviewer_role, dict(permission_codes=['portal:access', 'flow:read', 'flow:write', 'employee:read'],
        data_scope_type='self', field_visibility={'flow:view_other_sensitive': {'approval': 'visible' if visible else 'hidden'}}))
    assert changed.status_code == 200
    # 只重设本用例自己的合成审批账号，正常首登改密；口令仅在测试内存。
    first_password, final_password = secrets.token_hex(12), secrets.token_hex(12)
    reset = await s.admin.patch(f'/api/v1/rbac/users/{s.tf_reviewer_id}', json={'reset_password': first_password})
    assert reset.status_code == 200
    async with s.factory() as db:
        username = await db.scalar(select(User.username).where(User.id == s.tf_reviewer_id))
    async def login(password):
        reply = await s.tf_reviewer.post('/api/v1/auth/login', json={'username': username, 'password': password})
        assert reply.status_code == 200
        s.tf_reviewer.headers['X-CSRF-Token'] = s.tf_reviewer.cookies.get('csrf_token')
    await login(first_password)
    assert (await s.tf_reviewer.post('/api/v1/auth/change-password', json={'old_password': first_password, 'new_password': final_password})).status_code == 200
    await login(final_password)
    me = await s.tf_reviewer.get('/api/v1/auth/me')
    assert me.status_code == 200 and not me.json()['is_super'] and me.json()['employee_id'] != s.people[0]
    own_employee = me.json()['employee_id']
    assert (await s.tf_reviewer.get(f'/api/v1/employees/{own_employee}')).status_code == 200
    assert (await s.tf_reviewer.get(f'/api/v1/employees/{s.people[0]}')).status_code == 404
    assert (await s.tf_reviewer.get('/api/v1/training/plans')).status_code == 403
    made, _ = await create(s); iid = made.json()['instance_id']
    row = await todo(s, iid)
    assert row['form']['training_plan_name'] == ('培训审批流程合成计划0' if visible else '***')
    assert row['can_act'] is visible
    assert (await s.tf_reviewer.get(f'/api/v1/employees/{s.people[0]}')).status_code == 404
    same(await protected_state(s), original)


@pytest.mark.asyncio
async def test_real_legacy_plan_id_without_captured_name_is_not_backfilled_from_today_directory(training_flow_case):
    s = training_flow_case
    iid = await legacy_pending(s, plan=True)
    before = await flow_state(s)
    row = await todo(s, iid)
    assert row['form']['training_plan_id'] == s.tf_plans[0]
    assert 'training_plan_name' not in row['form']
    own = await s.tf_worker.get(f'/api/v1/my/requests/{iid}')
    assert own.status_code == 200 and 'training_plan_name' not in own.json()['form']
    same(await flow_state(s), before)


@pytest.mark.asyncio
async def test_normal_resubmission_captures_new_selected_plan_name(training_flow_case):
    s = training_flow_case
    original = await protected_state(s)
    made, _ = await create(s); iid = made.json()['instance_id']
    assert (await act(s, iid, 'reject')).status_code == 200
    changed = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail': {'training_plan_id': s.tf_plans[1]}})
    assert changed.status_code == 200
    row = await todo(s, iid)
    assert row['form']['training_plan_id'] == s.tf_plans[1]
    assert row['form']['training_plan_name'] == '培训审批流程合成计划1'
    same(await protected_state(s), original)


@pytest.mark.asyncio
async def test_plan_name_is_not_a_client_input_field(training_flow_case):
    s = training_flow_case
    before = await flow_state(s)
    response = await s.tf_worker.post('/api/v1/my/requests', json={'request_type': 'training', 'title': '填写计划名称的普通表单校验',
        'detail': {'training_plan_id': s.tf_plans[0], 'training_plan_name': '浏览器自行填写的名字'}})
    assert response.status_code == 422
    same(await flow_state(s), before)
