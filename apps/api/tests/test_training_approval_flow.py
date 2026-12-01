"""培训申请到正式报名的流程检查；只在服务器隔离库执行。"""
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.approval import FlowInstance, FlowNodeInstance, FlowTemplate
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer
from tests.test_payroll_transactions import payroll_transactions
from tests.training_approval_fixtures import (
    definition, flow_state, portal_login, protected_state, publish_definition, same, training_flow_case,
)


def body(s, plan=None):
    return dict(request_type='training', title='选择明确计划的培训申请', request_id=str(uuid4()),
                detail={'training_plan_id': plan or s.tf_plans[0], 'note': '参加已开放的培训'})


async def create(s, *, request=None, client=None):
    request = request or body(s)
    response = await (client or s.tf_worker).post('/api/v1/my/requests', json=request)
    assert response.status_code == 201, response.text
    return response, request


async def node(s, iid, actor=None):
    async with s.factory() as db:
        return (await db.scalars(select(FlowNodeInstance.id).where(
            FlowNodeInstance.instance_id == iid, FlowNodeInstance.status == 'pending',
            FlowNodeInstance.assignee_id == (actor or s.tf_reviewer_id)))).one()


async def act(s, iid, action='approve', *, client=None, actor=None):
    nid = await node(s, iid, actor)
    return await (client or s.tf_reviewer).post(f'/api/v1/my/todo/{nid}/act', json={'action': action})


def reservations(value, iid):
    return [row for row in value['training_reservation'].values() if row['instance_id'] == iid]


def entries(value, plan=None):
    return [row for row in value['training_enrollment'].values() if plan is None or row['plan_id'] == plan]


async def assert_approved(s, iid, plan):
    value = await flow_state(s)
    assert value['flow_instance'][iid]['status'] == 'approved'
    live = [row for row in reservations(value, iid) if row['status'] == 'confirmed']
    assert len(live) == 1
    entry = next(row for row in entries(value, plan) if row['id'] == live[0]['enrollment_id'])
    assert (entry['plan_id'], entry['employee_id'], entry['status'], entry['score']) == (plan, s.people[0], 'enrolled', None)
    assert not any(row['status'] == 'held' for row in reservations(value, iid))
    return value


@pytest.mark.asyncio
async def test_normal_role_approval_turns_hold_into_one_enrollment(training_flow_case):
    s = training_flow_case; original = await protected_state(s)
    response, request = await create(s); iid = response.json()['instance_id']
    assert response.json()['status'] == 'pending' and '预留' in response.json()['message']
    value = await flow_state(s)
    held = reservations(value, iid)
    assert len(held) == 1 and held[0]['status'] == 'held' and held[0]['enrollment_id'] is None
    assert entries(value) == []
    duplicate, _ = await create(s, request=request)
    assert duplicate.json()['instance_id'] == iid and duplicate.json()['idempotent'] is True
    same(await flow_state(s), value)
    nid = await node(s, iid)
    done = await act(s, iid)
    assert done.status_code == 200 and done.json()['status'] == 'approved' and '正式报名' in done.json()['message']
    after = await assert_approved(s, iid, s.tf_plans[0])
    repeated = await s.tf_reviewer.post(f'/api/v1/my/todo/{nid}/act', json={'action': 'approve'})
    assert repeated.status_code == 404
    same(await flow_state(s), after)
    own = await s.tf_worker.get('/api/v1/my/training')
    assert own.status_code == 200
    confirmed, = reservations(after, iid)
    matching = [row for row in own.json() if row['enrollment_id'] == confirmed['enrollment_id']]
    assert len(matching) == 1
    assert matching[0]['status'] == 'enrolled' and matching[0]['plan_title'] == '培训审批流程合成计划0'
    same(await protected_state(s), original)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['reject', 'withdraw', 'terminate'])
async def test_finished_without_approval_releases_but_retains_hold_history(training_flow_case, operation):
    s = training_flow_case; original = await protected_state(s)
    created, _ = await create(s); iid = created.json()['instance_id']
    old = reservations(await flow_state(s), iid)[0]
    if operation == 'reject':
        response = await act(s, iid, 'reject'); expected = 'rejected'
    elif operation == 'withdraw':
        response = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/withdraw', json={'comment': '不再参加'})
        expected = 'withdrawn'
    else:
        response = await s.tf_reviewer.post(f'/api/v1/flow/instances/{iid}/terminate', json={'reason': '培训申请结束办理'})
        expected = 'terminated'
    assert response.status_code == 200 and response.json()['status'] == expected
    value = await flow_state(s)
    held = reservations(value, iid)
    assert len(held) == 1 and held[0]['id'] == old['id'] and held[0]['status'] == 'released'
    assert held[0]['enrollment_id'] is None and entries(value) == []
    same(await protected_state(s), original)


@pytest.mark.asyncio
@pytest.mark.parametrize('strategy', ['to_previous', 'to_applicant'])
@pytest.mark.parametrize('change_plan', [False, True])
async def test_rejected_request_resubmits_under_both_existing_instance_strategies(training_flow_case, strategy, change_plan):
    s = training_flow_case; original = await protected_state(s)
    created, _ = await create(s); iid = created.json()['instance_id']
    # 现有实例支持两种策略；只为本例准备该字段，不冒充页面已提供策略设置。
    async with s.factory() as db:
        instance = await db.get(FlowInstance, iid); instance.reject_strategy = strategy; await db.commit()
    rejected = await act(s, iid, 'reject'); assert rejected.status_code == 200
    before = await flow_state(s); released = reservations(before, iid)[0]
    selected = s.tf_plans[1 if change_plan else 0]
    resubmitted = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={
        'detail': {'training_plan_id': selected, 'note': '重新选择计划后提交'}})
    assert resubmitted.status_code == 200 and resubmitted.json()['status'] == 'pending', resubmitted.text
    current = await flow_state(s); history = reservations(current, iid)
    assert len(history) == 2
    same(next(row for row in history if row['id'] == released['id']), released)
    held = [row for row in history if row['status'] == 'held']
    assert len(held) == 1 and held[0]['plan_id'] == selected and held[0]['id'] != released['id']
    assert entries(current) == []
    done = await act(s, iid); assert done.status_code == 200
    await assert_approved(s, iid, selected)
    same(await protected_state(s), original)


@pytest.mark.asyncio
async def test_training_request_requires_explicit_integer_plan_and_rejects_spoofed_fields(training_flow_case):
    s = training_flow_case; before = await flow_state(s); original = await protected_state(s)
    invalid = [{}, {'note': '只写名称不能确定培训'}, *[{'training_plan_id': value} for value in (None, 0, -1, '1', 1.5, True, 2147483648)],
        {'training_plan_id': s.tf_plans[0], 'employee_id': s.people[2]},
        {'training_plan_id': s.tf_plans[0], 'reservation_id': 1}]
    for detail in invalid:
        request = body(s); request['detail'] = detail
        response = await s.tf_worker.post('/api/v1/my/requests', json=request)
        assert response.status_code == 422
        same(await flow_state(s), before)
    direct = await s.tf_worker.post('/api/v1/my/requests', json=body(s, s.tf_plans[2]))
    assert direct.status_code == 409
    same(await flow_state(s), before)
    same(await protected_state(s), original)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['notify_end', 'auto_same', 'empty_skip'])
async def test_existing_automatic_completion_paths_also_confirm_training(training_flow_case, mode):
    s = training_flow_case; original = await protected_state(s)
    await publish_definition(s, definition(s.uid if mode == 'auto_same' else s.tf_reviewer_id, mode=mode))
    response, _ = await create(s)
    assert response.json()['status'] == 'approved' and '正式报名' in response.json()['message']
    await assert_approved(s, response.json()['instance_id'], s.tf_plans[0])
    same(await protected_state(s), original)


@pytest.mark.asyncio
async def test_cannot_start_flow_rolls_back_new_instance_and_hold(training_flow_case):
    s = training_flow_case
    await publish_definition(s, definition(s.tf_reviewer_id, mode='empty_terminate'))
    before = await flow_state(s); original = await protected_state(s)
    response = await s.tf_worker.post('/api/v1/my/requests', json=body(s))
    assert response.status_code == 404
    same(await flow_state(s), before)
    same(await protected_state(s), original)

    # 支持性配置准备：本例自己的模板停用，不假造申请或审批结果。
    async with s.factory() as db:
        template = await db.get(FlowTemplate, s.tf_template)
        template.status = 'disabled'
        await db.commit()
    before = await flow_state(s)
    unavailable = await s.tf_worker.post('/api/v1/my/requests', json=body(s))
    assert unavailable.status_code == 404
    assert '培训报名' in unavailable.json()['message']
    same(await flow_state(s), before)
    same(await protected_state(s), original)


@pytest.mark.asyncio
async def test_runtime_termination_after_one_approval_releases_hold(training_flow_case):
    s = training_flow_case
    await publish_definition(s, definition(s.tf_reviewer_id, mode='terminate_after_review'))
    created, _ = await create(s); iid = created.json()['instance_id']
    response = await act(s, iid)
    assert response.status_code == 200 and response.json()['status'] == 'terminated' and '终止' in response.json()['message']
    value = await flow_state(s)
    assert reservations(value, iid)[0]['status'] == 'released' and entries(value) == []


@pytest.mark.asyncio
async def test_held_seat_remains_until_all_required_approvals_finish(training_flow_case):
    s = training_flow_case; value = definition(s.tf_reviewer_id)
    value['nodes'][0]['approver_rule']['user_ids'] = [s.tf_reviewer_id, s.aid]
    value['nodes'][0]['need_all_or'] = 'all'
    await publish_definition(s, value)
    original = await protected_state(s)
    created, _ = await create(s); iid = created.json()['instance_id']
    first = await act(s, iid)
    assert first.status_code == 200 and first.json()['status'] == 'pending'
    value = await flow_state(s)
    assert reservations(value, iid)[0]['status'] == 'held' and entries(value) == []
    second = await act(s, iid, client=s.admin, actor=s.aid)
    assert second.status_code == 200 and second.json()['status'] == 'approved'
    await assert_approved(s, iid, s.tf_plans[0])
    same(await protected_state(s), original)


async def legacy_pending(s, *, plan=False):
    async with s.factory() as db:
        template = await db.get(FlowTemplate, s.tf_template)
        prefix = 'legacy-training-' + uuid4().hex
        form = {'title': '保留的旧培训申请', 'note': '旧自由填写记录',
                'applicant_employee_id': s.people[0], 'applicant_name': s.tf_applicant_name}
        if plan:
            form['training_plan_id'] = 2147483648 if plan == 'oversized' else s.tf_plans[0]
        instance = FlowInstance(business_type='training', business_id=prefix,
            template_version_id=template.current_version_id, applicant_id=s.uid, status='pending',
            current_node_key='review', form_snapshot=form, idempotency_key=prefix)
        db.add(instance); await db.flush()
        db.add(FlowNodeInstance(instance_id=instance.id, node_key='review', node_type='approval',
            name='旧待办', assignee_id=s.tf_reviewer_id, status='pending', dedup_key=prefix + ':0'))
        await db.commit(); return instance.id


@pytest.mark.asyncio
@pytest.mark.parametrize('plan', [False, True, 'oversized'])
async def test_legacy_pending_request_is_readable_but_not_automatically_enrolled(training_flow_case, plan):
    s = training_flow_case; iid = await legacy_pending(s, plan=plan)
    before = await flow_state(s); original = await protected_state(s)
    detail = await s.tf_worker.get(f'/api/v1/my/requests/{iid}')
    assert detail.status_code == 200
    response = await act(s, iid)
    assert response.status_code == 409
    if plan == 'oversized':
        assert '重新' in response.json()['message']
    same(await flow_state(s), before)
    same(await protected_state(s), original)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['reject', 'withdraw', 'terminate'])
async def test_legacy_without_hold_can_end_without_creating_enrollment(training_flow_case, operation):
    s = training_flow_case; iid = await legacy_pending(s); original = await protected_state(s)
    if operation == 'reject':
        response = await act(s, iid, 'reject')
    elif operation == 'withdraw':
        response = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/withdraw', json={})
    else:
        response = await s.tf_reviewer.post(f'/api/v1/flow/instances/{iid}/terminate', json={'reason': '结束旧申请'})
    assert response.status_code == 200
    value = await flow_state(s)
    assert reservations(value, iid) == [] and entries(value) == []
    same(await protected_state(s), original)


@pytest.mark.asyncio
async def test_legacy_rejected_request_can_explicitly_select_plan_before_resubmission(training_flow_case):
    s = training_flow_case; iid = await legacy_pending(s)
    assert (await act(s, iid, 'reject')).status_code == 200
    bad = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail': {}})
    assert bad.status_code == 422
    resubmitted = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={'detail': {'training_plan_id': s.tf_plans[1]}})
    assert resubmitted.status_code == 200 and resubmitted.json()['status'] == 'pending'
    assert reservations(await flow_state(s), iid)[0]['plan_id'] == s.tf_plans[1]
    assert (await act(s, iid)).status_code == 200
    await assert_approved(s, iid, s.tf_plans[1])


@pytest.mark.asyncio
async def test_existing_portal_assignee_and_manager_guards_are_preserved(training_flow_case):
    s = training_flow_case; created, _ = await create(s); iid = created.json()['instance_id']; nid = await node(s, iid)
    before = await flow_state(s)
    assert (await s.tf_worker.post(f'/api/v1/my/todo/{nid}/act', json={'action': 'approve'})).status_code == 404
    assert (await s.tf_worker.post(f'/api/v1/flow/instances/{iid}/terminate', json={'reason': '无权终止'})).status_code == 403
    blocked = await portal_login(s, permissions=())
    assert (await blocked.post('/api/v1/my/requests', json=body(s))).status_code == 403
    assert (await blocked.post(f'/api/v1/my/requests/{iid}/withdraw', json={})).status_code == 403
    same(await flow_state(s), before)
