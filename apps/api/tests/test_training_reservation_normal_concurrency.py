"""培训最后名额的普通业务并发验收；真实登录/申请/审批，仅服务器隔离库运行。"""
import asyncio
from copy import deepcopy
from datetime import date, timedelta
import json
import re
import secrets
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.system import User, UserRole
from app.models.training import TrainingEnrollment, TrainingExamAttempt, TrainingPlan, TrainingPlanCourse, TrainingReservation
from tests.rbac_client import patch_role, post_account
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_legacy_payroll_sources import protected


def columns(row, model):
    return {column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns}


async def old_training(s):
    async with s.factory() as db:
        return {model.__tablename__: [columns(row, model) for row in (await db.scalars(
            select(model).where(model.plan_id != s.reservation_plan).order_by(model.id))).all()]
            for model in (TrainingEnrollment, TrainingExamAttempt)}


@pytest_asyncio.fixture
async def normal_approval_capacity(training_writer, payroll_transactions):
    s = training_writer
    assert s is payroll_transactions
    s.reservation_plan = None
    s.reservation_template = None
    second_id = None
    try:
        # 正常管理操作形成非空旧成绩；并发业务全过程不得影响这份及其他旧成绩。
        scheduled = await s.admin.put(f'/api/v1/training/plans/{s.plan}',
            json=dict(training_date=str(date.today() - timedelta(days=10))))
        assert scheduled.status_code == 200
        recorded = await s.admin.post(f'/api/v1/training/enrollments/{s.entry}/record',
            params=dict(status='completed', score=89))
        assert recorded.status_code == 200
        locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
        assert locked.status_code == 200
        changed = await patch_role(s.admin, s.rid, dict(permission_codes=['portal:access'], data_scope_type='self'))
        assert changed.status_code == 200
        first, logged = await s.login()
        assert logged.status_code == 200
        prefix, old_password, new_password = 'TRC-' + uuid4().hex[:12], secrets.token_hex(12), secrets.token_hex(12)
        created = await post_account(s.admin, '/api/v1/rbac/users', dict(username=prefix,
            password=old_password, employee_id=s.people[1], role_ids=[s.rid]))
        assert created.status_code == 201
        second_id = created.json()['id']
        second = s.client()
        async def second_login(password):
            result = await second.post('/api/v1/auth/login', json=dict(username=prefix, password=password))
            assert result.status_code == 200
            second.headers['X-CSRF-Token'] = second.cookies.get('csrf_token')
        await second_login(old_password)
        assert (await second.post('/api/v1/auth/change-password', json=dict(
            old_password=old_password, new_password=new_password))).status_code == 200
        await second_login(new_password)
        s.applicants = [first, second]
        for client, user_id, employee_id in zip(s.applicants, [s.uid, second_id], s.people[:2]):
            me = await client.get('/api/v1/auth/me')
            assert me.status_code == 200 and client.cookies.get('session_id')
            assert me.json()['user_id'] == user_id and me.json()['employee_id'] == employee_id
            assert not me.json()['is_super'] and set(me.json()['permissions']) == {'portal:access'}
        # 新建独立测试模板，不覆盖任何既有培训模板、定义或运行中实例。
        existing = await s.admin.get('/api/v1/flow/templates')
        assert existing.status_code == 200
        assert not any(row['business_type'] == 'training' for row in existing.json()), '须使用独立测试库，不能覆盖已有培训模板'
        definition = dict(nodes=[dict(id='review', type='approval', name='培训负责人审批',
            approver_rule=dict(type='specified_user', user_ids=[s.aid])), dict(id='end', type='end', name='结束')],
            config=dict(auto_pass_same_person=False, auto_pass_approved=False))
        created = await s.admin.post('/api/v1/flow/templates', json=dict(business_type='training',
            name='普通并发培训审批', definition=definition))
        assert created.status_code == 201, created.text
        s.reservation_template = created.json()['id']
        s.reservation_version = created.json()['version_id']
        assert (await s.admin.post(f'/api/v1/flow/templates/{s.reservation_template}/publish', json={})).status_code == 200
        created = await s.admin.post('/api/v1/training/plans', json=dict(course_id=s.course,
            title='仅一个名额的普通审批培训', training_date=str(date.today() + timedelta(days=30)),
            capacity=1, approval_required=True))
        assert created.status_code == 201
        s.reservation_plan = created.json()['plan_id']
        assert (await s.admin.post(f'/api/v1/training/plans/{s.reservation_plan}/publish', json={})).status_code == 200
        s.old_training = await old_training(s)
        s.old_payroll = await protected(s)
        assert any(row['id'] == s.entry and row['score'] == 89 and row['status'] == 'completed'
            for row in s.old_training['training_enrollment'])
        assert s.old_payroll['tax_ledger'], '须有真实旧工资税费，不能以空表代替保护检查'
        yield s
    finally:
        if second_id is not None:
            from app.core.session import invalidate_sessions_for_users
            await invalidate_sessions_for_users(s.redis, [second_id])
        async with s.factory() as db:
            if s.reservation_template is not None:
                ids = select(FlowInstance.id).where(FlowInstance.template_version_id == s.reservation_version)
                await db.execute(delete(TrainingReservation).where(TrainingReservation.instance_id.in_(ids)))
                for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                    await db.execute(delete(model).where(model.instance_id.in_(ids)))
                await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(ids)))
                template = await db.get(FlowTemplate, s.reservation_template)
                template.current_version_id = None
                await db.flush()
                versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == s.reservation_template)
                await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == s.reservation_template))
                await db.delete(template)
            if s.reservation_plan is not None:
                await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.plan_id == s.reservation_plan))
                await db.execute(delete(TrainingPlanCourse).where(TrainingPlanCourse.plan_id == s.reservation_plan))
                await db.execute(delete(TrainingPlan).where(TrainingPlan.id == s.reservation_plan))
            if second_id is not None:
                await db.execute(delete(UserRole).where(UserRole.user_id == second_id))
                await db.execute(delete(User).where(User.id == second_id))
            await db.commit()


def request_body(s, *, request_id=None):
    return dict(request_type='training', title='正常申请最后一个培训名额', request_id=request_id or str(uuid4()),
        detail=dict(training_plan_id=s.reservation_plan, note='普通并发业务验收'))


async def plan_state(s):
    async with s.factory() as db:
        conditions = [(TrainingReservation, TrainingReservation.plan_id == s.reservation_plan),
            (TrainingEnrollment, TrainingEnrollment.plan_id == s.reservation_plan),
            (FlowInstance, FlowInstance.template_version_id == s.reservation_version)]
        return {model.__tablename__: [columns(row, model) for row in (await db.scalars(
            select(model).where(condition).order_by(model.id))).all()] for model, condition in conditions}


async def equal_remaining(s, *, held, enrolled, left):
    management = await s.admin.get('/api/v1/training/plans')
    assert management.status_code == 200
    plan = next(row for row in management.json() if row['id'] == s.reservation_plan)
    assert plan['approval_required'] and plan['capacity'] == 1
    assert (plan['reserved_count'], plan['enrolled']) == (held, enrolled)
    # 管理页现有显示是由这三个原字段算剩余，不虚构不存在的seats_left字段。
    assert max(0, plan['capacity'] - plan['enrolled'] - plan['reserved_count']) == left
    views = []
    for client in s.applicants:
        result = await client.get('/api/v1/my/training/catalog')
        assert result.status_code == 200
        row = next(row for row in result.json() if row['plan_id'] == s.reservation_plan)
        assert row['seats_left'] == left and row['enrolled'] == enrolled
        views.append(row)
    assert await old_training(s) == s.old_training
    assert await protected(s) == s.old_payroll
    return views


async def actual_two_waits(s, holder_pid, tasks):
    for _ in range(800):
        async with s.factory() as db:
            rows = (await db.execute(text(
                "WITH RECURSIVE chain(pid) AS (SELECT CAST(:holder AS integer) UNION "
                " SELECT a.pid FROM pg_stat_activity a JOIN chain c ON c.pid=ANY(pg_blocking_pids(a.pid)) "
                " WHERE a.datname=current_database() AND a.wait_event_type='Lock') "
                " SELECT a.pid,a.query FROM pg_stat_activity a JOIN chain c ON c.pid=a.pid "
                " WHERE a.pid<>:holder AND a.wait_event_type='Lock'"), {'holder': holder_pid})).all()
        matched = []
        for pid, query in rows:
            if re.search(r'\bfrom\s+"?training_plan"?\b', query.lower()) and 'for update' in query.lower():
                matched.append((pid, 'plan_row'))
            elif 'pg_advisory_xact_lock' in query.lower():
                matched.append((pid, 'same_request_queue'))
        if len(matched) == 2:
            assert len({pid for pid, _ in matched}) == 2 and all(not task.done() for task in tasks)
            assert any(kind == 'plan_row' for _, kind in matched)
            return matched
        if any(task.done() for task in tasks):
            raise AssertionError('两份正常申请没有同时进入实际数据库排队，不能作为并发验收')
        await asyncio.sleep(.025)
    raise AssertionError('没有观察到两份正常申请到同一计划的实际等待链')


async def concurrent_submit(s, clients, bodies):
    holder, tasks, waits, responses = s.factory(), [], None, []
    try:
        await holder.begin()
        await holder.execute(select(TrainingPlan.id).where(TrainingPlan.id == s.reservation_plan).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        tasks = [asyncio.create_task(client.post('/api/v1/my/requests', json=body)) for client, body in zip(clients, bodies)]
        waits = await actual_two_waits(s, holder_pid, tasks)
    finally:
        await holder.rollback()
        await holder.close()
        if tasks:
            try:
                responses = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 30)
            except TimeoutError:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise
            print(json.dumps(dict(proof='TRAINING_APPROVAL_NORMAL_WAIT',
                observed_two_waits=bool(waits and len(waits) == 2), collected_requests=len(responses),
                statuses=[None if isinstance(response, BaseException) else response.status_code for response in responses],
                request_errors=sum(isinstance(response, BaseException) for response in responses))))
    assert len(responses) == 2 and all(not isinstance(response, BaseException) for response in responses)
    return responses, waits


async def act(s, instance_id, action='approve'):
    async with s.factory() as db:
        nodes = list((await db.scalars(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == instance_id, FlowNodeInstance.status == 'pending'))).all())
        assert len(nodes) == 1 and nodes[0].assignee_id == s.aid
        node_id = nodes[0].id
    result = await s.admin.post(f'/api/v1/my/todo/{node_id}/act', json=dict(action=action))
    assert result.status_code == 200
    return result


async def assert_one_held(s, responses, applicants):
    statuses = [response.status_code for response in responses]
    assert sorted(statuses) == [201, 409]
    winner = statuses.index(201)
    instance_id = responses[winner].json()['instance_id']
    state = await plan_state(s)
    hold, = state['training_reservation']
    instance, = state['flow_instance']
    assert hold['status'] == 'held' and hold['employee_id'] == s.people[applicants[winner]]
    assert hold['instance_id'] == instance_id == instance['id'] and instance['status'] == 'pending'
    assert not state['training_enrollment']
    return applicants[winner], instance_id


async def approve_once(s, instance_id, employee_index):
    result = await act(s, instance_id)
    assert result.json()['status'] == 'approved'
    state = await plan_state(s)
    enrollment, = state['training_enrollment']
    assert enrollment['employee_id'] == s.people[employee_index] and enrollment['status'] == 'enrolled'
    assert enrollment['score'] is None
    confirmed = [row for row in state['training_reservation'] if row['status'] == 'confirmed']
    assert len(confirmed) == 1 and confirmed[0]['instance_id'] == instance_id and confirmed[0]['enrollment_id'] == enrollment['id']
    assert not any(row['status'] == 'held' for row in state['training_reservation'])
    views = await equal_remaining(s, held=0, enrolled=1, left=0)
    assert views[employee_index]['enrolled_by_me'] and views[employee_index]['reservation_status'] is None
    assert not views[1 - employee_index]['enrolled_by_me']
    return state


@pytest.mark.asyncio
async def test_two_real_employees_compete_normally_for_one_approval_place(normal_approval_capacity):
    s = normal_approval_capacity
    await equal_remaining(s, held=0, enrolled=0, left=1)
    responses, waits = await concurrent_submit(s, s.applicants, [request_body(s), request_body(s)])
    winner, instance_id = await assert_one_held(s, responses, [0, 1])
    views = await equal_remaining(s, held=1, enrolled=0, left=0)
    assert views[winner]['reservation_status'] == 'held' and not views[winner]['enrolled_by_me']
    assert views[1 - winner]['reservation_status'] is None
    state = await approve_once(s, instance_id, winner)
    print(json.dumps(dict(proof='TRAINING_APPROVAL_CAPACITY_NORMAL', scenario='two_employees',
        actual_waiters=len(waits), statuses=[r.status_code for r in responses],
        formal_enrollments=len(state['training_enrollment']), original_training_and_payroll_unchanged=True)))


@pytest.mark.asyncio
@pytest.mark.parametrize('same_identifier', [True, False])
async def test_same_employee_repeated_normal_submission_holds_only_one_place(normal_approval_capacity, same_identifier):
    s = normal_approval_capacity
    first = request_body(s)
    second = deepcopy(first) if same_identifier else request_body(s)
    responses, waits = await concurrent_submit(s, [s.applicants[0], s.applicants[0]], [first, second])
    if same_identifier:
        assert [r.status_code for r in responses] == [201, 201]
        assert len({r.json()['instance_id'] for r in responses}) == 1
        assert {r.json()['idempotent'] for r in responses} == {False, True}
    else:
        await assert_one_held(s, responses, [0, 0])
    state = await plan_state(s)
    assert len(state['flow_instance']) == len(state['training_reservation']) == 1
    assert state['training_reservation'][0]['status'] == 'held'
    assert not state['training_enrollment']
    await equal_remaining(s, held=1, enrolled=0, left=0)
    print(json.dumps(dict(proof='TRAINING_APPROVAL_CAPACITY_NORMAL', scenario='same_employee',
        same_identifier=same_identifier, actual_waiters=len(waits),
        statuses=[r.status_code for r in responses], saved_requests=1, held_places=1,
        original_training_and_payroll_unchanged=True)))


@pytest.mark.asyncio
@pytest.mark.parametrize('release_action', ['reject', 'withdraw'])
async def test_released_last_place_can_be_applied_for_by_other_employee_with_normal_retry(normal_approval_capacity, release_action):
    s = normal_approval_capacity
    responses, _ = await concurrent_submit(s, s.applicants, [request_body(s), request_body(s)])
    winner, instance_id = await assert_one_held(s, responses, [0, 1])
    if release_action == 'reject':
        released = await act(s, instance_id, 'reject')
        assert released.json()['status'] == 'rejected'
    else:
        released = await s.applicants[winner].post(f'/api/v1/my/requests/{instance_id}/withdraw', json=dict(comment='正常撤回培训申请'))
        assert released.status_code == 200 and released.json()['status'] == 'withdrawn'
    returned = await plan_state(s)
    assert returned['training_reservation'][0]['status'] == 'released' and not returned['training_enrollment']
    await equal_remaining(s, held=0, enrolled=0, left=1)
    other, body = 1 - winner, request_body(s)
    retries, waits = await concurrent_submit(s, [s.applicants[other], s.applicants[other]], [body, deepcopy(body)])
    assert [result.status_code for result in retries] == [201, 201]
    assert len({result.json()['instance_id'] for result in retries}) == 1
    assert {result.json()['idempotent'] for result in retries} == {False, True}
    new_id = retries[0].json()['instance_id']
    assert new_id != instance_id
    await equal_remaining(s, held=1, enrolled=0, left=0)
    state = await approve_once(s, new_id, other)
    assert len(state['flow_instance']) == 2
    assert sorted(row['status'] for row in state['training_reservation']) == ['confirmed', 'released']
    print(json.dumps(dict(proof='TRAINING_APPROVAL_CAPACITY_NORMAL', scenario='released_place',
        release_action=release_action, actual_retry_waiters=len(waits), saved_requests=2,
        formal_enrollments=1, management_and_portal_remaining_equal=True,
        original_training_and_payroll_unchanged=True)))
