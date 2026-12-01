"""员工请假新建、最后批准、本人撤回：真实业务锁等待期间退出原登录。"""
import asyncio
from copy import deepcopy
from datetime import date
from decimal import Decimal
import json
import re
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text

from app.models.approval import ApprovalBusinessEffect, FlowInstance, FlowNodeInstance
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import DataScopeRule, Permission, Role, RolePermission, User, UserRole
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_request_contract import concurrent_requests, DETAILS  # noqa: F401
from tests.test_leave_management_waiting_access import SNAPSHOT_MODELS


MODELS = (*SNAPSHOT_MODELS, User, Role, Permission, RolePermission, UserRole, DataScopeRule,
          PayrollTaxInput, PayrollTaxPolicy, EmployeeInsurance, SiPolicy, SiPolicyRate)


async def source_state(s):
    async with s.factory() as db:
        state = {}
        for model in MODELS:
            table = model.__table__
            state[table.name] = {
                tuple(row[column.name] for column in table.primary_key.columns): deepcopy(dict(row))
                for row in (await db.execute(select(table))).mappings()
            }
        return state


def assert_same_source(actual, expected):
    # 布尔值断言避免失败日志展开账号口令摘要和工资资料。
    same = actual == expected
    assert same, '原申请、额度、审批、角色账号或工资税费资料有未授权变化'


def request_body(day, title):
    detail = deepcopy(DETAILS['leave'])
    detail.update(start_date=day, end_date=day, note='真实员工请假等待核对')
    return dict(request_type='leave', title=title, request_id=str(uuid4()), detail=detail)


async def submit_pending(s, client, body):
    response = await client.post('/api/v1/my/requests', json=body)
    assert response.status_code == 201
    assert response.json()['status'] == 'pending' and not response.json()['idempotent']
    iid = response.json()['instance_id']
    async with s.factory() as db:
        instance = await db.get(FlowInstance, iid)
        assert instance.applicant_id == s.uid
        nodes = (await db.scalars(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == iid))).all()
        assert len(nodes) == 1 and nodes[0].status == 'pending' and nodes[0].assignee_id == s.aid
        return iid, nodes[0].id


async def approve(s, client, iid, nid):
    response = await client.post(f'/api/v1/my/todo/{nid}/act', json={'action': 'approve'})
    assert response.status_code == 200 and response.json()['status'] == 'approved'
    async with s.factory() as db:
        effect = await db.get(ApprovalBusinessEffect, iid)
        instance = await db.get(FlowInstance, iid)
        assert effect is not None and instance.status == 'approved'
        assert effect.source_id == instance.form_snapshot['_request']['source_id']
        assert effect.payload_hash == instance.form_snapshot['_request']['last_payload_hash']


async def actual_wait(s, holder_pid, pending, operation, requester=None):
    table = 'flow_instance' if operation == 'withdraw' else 'app_user'
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text(
                "SELECT pid, query, wait_event FROM pg_stat_activity "
                "WHERE datname=current_database() AND wait_event_type='Lock' "
                "AND :holder=ANY(pg_blocking_pids(pid))"
            ), {'holder': holder_pid})).mappings().all()
        for row in rows:
            query = row['query'].lower()
            if (re.search(r'\bfrom\s+"?' + table + r'"?\b', query)
                    and 'for update' in query and row['wait_event'] != 'advisory'
                    and (requester is None or row['pid'] == requester)):
                assert not pending.done()
                return row['pid']
        if pending.done():
            raise AssertionError('保存未等待指定申请人或原申请记录，不能作为在途反例')
        await asyncio.sleep(.025)
    raise AssertionError('没有指定持锁连接的真实数据库阻塞证据')


def changed_fields(expected, after, table, key, fields):
    row = expected[table][key]
    current = after[table][key]
    if 'updated_at' in fields:
        assert current['updated_at'] >= row['updated_at']
    for field in fields:
        row[field] = deepcopy(current[field])


def add_target_rows(expected, before, after, table, belongs, count=None):
    added = set(after[table]) - set(before[table])
    if count is not None:
        assert len(added) == count
    for key in added:
        assert belongs(after[table][key]), '新记录必须只属于本次申请'
        expected[table][key] = deepcopy(after[table][key])
    return [after[table][key] for key in added]


def normal_changes(s, before, after, operation, iid, nid, eid, body):
    expected = deepcopy(before)
    instance = after['flow_instance'][(iid,)]
    assert instance['applicant_id'] == s.uid and instance['business_type'] == 'leave'
    assert instance['form_snapshot']['applicant_employee_id'] == eid
    form = instance['form_snapshot']
    assert form['start_date'] == form['end_date'] == '2026-11-04'
    assert Decimal(form['days']) == 1
    source = str(UUID(form['_request']['source_id']))
    assert instance['business_id'] == 'myreq-' + source
    assert form['_request']['owner_employee_id'] == eid
    if operation == 'create':
        assert instance['status'] == 'pending' and instance['action_count'] == 0
        assert form['_request']['client_request_id'] == body['request_id']
        add_target_rows(expected, before, after, 'flow_instance', lambda row: row['id'] == iid, 1)
        nodes = add_target_rows(expected, before, after, 'flow_node_instance',
                                lambda row: row['instance_id'] == iid, 1)
        assert nodes[0]['assignee_id'] == s.aid and nodes[0]['status'] == 'pending'
        usages = add_target_rows(expected, before, after, 'leave_usage',
                                 lambda row: row['instance_id'] == iid, 1)
        assert usages[0]['state'] == 'reserved' and usages[0]['employee_id'] == eid
        add_target_rows(expected, before, after, 'flow_action_log', lambda row: row['instance_id'] == iid)
    else:
        assert instance['status'] == ('approved' if operation == 'approve' else 'withdrawn')
        assert instance['action_count'] == (1 if operation == 'approve' else 0)
        assert instance['finished_at'] is not None
        changed_fields(expected, after, 'flow_instance', (iid,),
                       ['status', 'action_count', 'finished_at', 'updated_at'])
        node = after['flow_node_instance'][(nid,)]
        assert node['status'] == ('approved' if operation == 'approve' else 'cancelled')
        assert node['approved_count'] == (1 if operation == 'approve' else 0)
        changed_fields(expected, after, 'flow_node_instance', (nid,),
                       ['status', 'approved_count', 'updated_at'])
        usage_key = next(key for key, row in before['leave_usage'].items() if row['instance_id'] == iid)
        usage = after['leave_usage'][usage_key]
        assert usage['state'] == ('used' if operation == 'approve' else 'released')
        changed_fields(expected, after, 'leave_usage', usage_key, ['state', 'leave_record_id', 'updated_at'])
        logs = add_target_rows(expected, before, after, 'flow_action_log',
                               lambda row: row['instance_id'] == iid, 1)
        assert logs[0]['action'] == ('approve' if operation == 'approve' else 'withdraw')
        assert logs[0]['actor_id'] == (s.aid if operation == 'approve' else s.uid)
        if operation == 'approve':
            records = add_target_rows(expected, before, after, 'leave_record',
                                      lambda row: row['approval_instance_id'] == iid, 1)
            record = records[0]
            assert record['employee_id'] == eid and record['status'] == 'approved'
            assert record['leave_type'] == 'personal' and record['leave_days'] == 1
            assert record['start_date'] == record['end_date'] == date(2026, 11, 4)
            assert (record['start_minute'], record['end_minute']) == (0, 1440)
            assert usage['leave_record_id'] == record['id']
            effects = add_target_rows(expected, before, after, 'approval_business_effect',
                                      lambda row: row['instance_id'] == iid, 1)
            assert effects[0]['leave_record_id'] == record['id'] and effects[0]['source_id'] == source
            assert effects[0]['payload_hash'] == form['_request']['last_payload_hash']
            changes = add_target_rows(expected, before, after, 'attendance_change',
                                      lambda row: row['leave_record_id'] == record['id'], 1)
            assert changes[0]['employee_id'] == eid
            assert changes[0]['start_date'] == changes[0]['end_date'] == date(2026, 11, 4)
    assert_same_source(after, expected)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', [
    pytest.param('create', 'none', id='create-none'),
    pytest.param('create', 'logout', id='create-logout'),
    pytest.param('approve', 'none', id='approve-none'),
    pytest.param('approve', 'logout', id='approve-logout'),
    pytest.param('withdraw', 'none', id='withdraw-none'),
    pytest.param('withdraw', 'logout', id='withdraw-logout'),
])
async def test_portal_leave_rechecks_original_login_after_business_wait(concurrent_requests, operation, change):
    s = concurrent_requests
    employee, response = await s.login()
    assert response.status_code == 200
    approver, response = await s.login(is_admin=True)
    assert response.status_code == 200
    async with s.factory() as db:
        eid = (await db.get(User, s.uid)).employee_id
    assert eid and s.uid != s.aid
    # 每项先建立一张真实审批生效的旧单，后续始终逐字段保护它及工资税费原资料。
    guard_iid, guard_nid = await submit_pending(s, employee, request_body('2026-11-02', '应保留的原请假单'))
    await approve(s, approver, guard_iid, guard_nid)
    body = request_body('2026-11-04', '员工申请真实等待检查')
    iid = nid = None
    if operation != 'create':
        iid, nid = await submit_pending(s, employee, body)
    actor = approver if operation == 'approve' else employee
    sid = actor.cookies.get('session_id')
    assert sid and await s.redis.exists('session:' + sid)
    probe = s.client()
    probe.cookies.set('session_id', sid)
    before = await source_state(s)
    async with s.factory() as holder:
        await holder.begin()
        if operation == 'withdraw':
            await holder.execute(select(FlowInstance.id).where(FlowInstance.id == iid).with_for_update())
        else:
            # 申请人的锁，不是审批经办的账号锁；两者在最终批准样本中不同。
            await holder.execute(select(User.id).where(User.id == s.uid).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        if operation == 'create':
            pending = asyncio.create_task(actor.post('/api/v1/my/requests', json=body))
        elif operation == 'approve':
            pending = asyncio.create_task(actor.post(f'/api/v1/my/todo/{nid}/act', json={'action': 'approve'}))
        else:
            pending = asyncio.create_task(actor.post(f'/api/v1/my/requests/{iid}/withdraw', json={'comment': '本人撤回核对'}))
        invalidated = False
        try:
            requester_pid = await actual_wait(s, holder_pid, pending, operation)
            if change == 'logout':
                exited = await asyncio.wait_for(actor.post('/api/v1/auth/logout'), 15)
                assert exited.status_code == 200
                denied = (await probe.get('/api/v1/auth/me')).status_code == 401
                invalidated = denied and not await s.redis.exists('session:' + sid)
                assert invalidated, '须重放原Cookie确认退出生效，不能只看客户端清空Cookie'
            else:
                assert (await probe.get('/api/v1/auth/me')).status_code == 200
            # 退出不应改动任何数据库资料；同一请求在退出后仍须实际排队。
            assert_same_source(await source_state(s), before)
            await actual_wait(s, holder_pid, pending, operation, requester_pid)
        finally:
            await holder.rollback()
            response = await asyncio.wait_for(pending, 30)
    after = await source_state(s)
    expected_status = 401 if change == 'logout' else 201 if operation == 'create' else 200
    preserved = after == before
    print('PORTAL_LEAVE_WAITING_SESSION ' + json.dumps({
        'operation': operation, 'change': change, 'actual_status': response.status_code,
        'expected_status': expected_status, 'blocker_pid': holder_pid, 'requester_pid': requester_pid,
        'real_business_wait_observed': True, 'same_request_waited_after_action': True,
        'original_cookie_invalidated_before_release': invalidated, 'all_source_unchanged': preserved,
        'business_changed': not preserved,
    }, sort_keys=True))
    assert response.status_code == expected_status
    if change == 'logout':
        assert_same_source(after, before)
    else:
        if operation == 'create':
            iid = response.json()['instance_id']
        normal_changes(s, before, after, operation, iid, nid, eid, body)
