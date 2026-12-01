"""培训最后名额的真实Cookie与数据库并发检查；仅在服务器隔离库执行。"""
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

from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance
from app.models.payroll import PayrollTask, PayrollDetail, PayrollDetailItem, TaxLedger
from app.models.system import Employee, User, UserRole
from app.models.training import TrainingCourse, TrainingPlan, TrainingPlanCourse, TrainingEnrollment
from tests.rbac_client import post_account
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer


def row_values(row, model):
    return {column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns}


async def capacity_state(s):
    details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(s.tids))
    conditions = [
        (TrainingCourse, TrainingCourse.id == s.course),
        (TrainingPlan, TrainingPlan.id.in_([s.plan, s.capacity_plan])),
        (TrainingPlanCourse, TrainingPlanCourse.plan_id.in_([s.plan, s.capacity_plan])),
        (TrainingEnrollment, TrainingEnrollment.plan_id.in_([s.plan, s.capacity_plan])),
        (Employee, Employee.id.in_([*s.people, s.eid])),
        (SalaryProfile, SalaryProfile.employee_id == s.eid),
        (EmployeeInsurance, EmployeeInsurance.employee_id == s.eid),
        (PayrollTask, PayrollTask.id.in_(s.tids)),
        (PayrollDetail, PayrollDetail.task_id.in_(s.tids)),
        (PayrollDetailItem, PayrollDetailItem.detail_id.in_(details)),
        (TaxLedger, TaxLedger.employee_id == s.eid),
    ]
    async with s.factory() as db:
        result = {}
        for model, condition in conditions:
            rows = (await db.scalars(select(model).where(condition))).all()
            result[model.__tablename__] = {row.id: row_values(row, model) for row in rows}
        return result


@pytest_asyncio.fixture
async def capacity_case(training_writer, payroll_transactions):
    s = training_writer
    assert s is payroll_transactions
    s.capacity_plan = None
    second_id = None
    try:
        # 保留一份真实锁定工资及个税，后续检查逐字段不变。
        locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
        assert locked.status_code == 200, locked.text
        prefix = 'TC-' + uuid4().hex[:12]
        old_password, new_password = secrets.token_hex(12), secrets.token_hex(12)
        created = await post_account(s.admin, '/api/v1/rbac/users', dict(
            username=prefix, password=old_password, employee_id=s.people[1], role_ids=[s.rid]))
        assert created.status_code == 201, created.text
        second_id = created.json()['id']
        second = s.client()

        async def sign_in(password):
            response = await second.post('/api/v1/auth/login', json={'username': prefix, 'password': password})
            assert response.status_code == 200, response.text
            second.headers['X-CSRF-Token'] = second.cookies.get('csrf_token')

        await sign_in(old_password)
        changed = await second.post('/api/v1/auth/change-password', json={
            'old_password': old_password, 'new_password': new_password})
        assert changed.status_code == 200, changed.text
        await sign_in(new_password)
        s.capacity_second = second
        created = await s.admin.post('/api/v1/training/plans', json={
            'course_id': s.course, 'title': '最后一个名额的合成培训',
            'training_date': (date.today() + timedelta(days=30)).isoformat(), 'capacity': 1})
        assert created.status_code == 201, created.text
        s.capacity_plan = created.json()['plan_id']
        published = await s.admin.post(f'/api/v1/training/plans/{s.capacity_plan}/publish', json={})
        assert published.status_code == 200, published.text
        before = await capacity_state(s)
        assert before['payroll_task'][s.tids[0]]['status'] == 'locked'
        assert before['tax_ledger'], '须有真实锁定后的税费资料，不以空表代替保护检查'
        yield s
    finally:
        if second_id is not None:
            from app.core.session import invalidate_sessions_for_users
            await invalidate_sessions_for_users(s.redis, [second_id])
        async with s.factory() as db:
            if s.capacity_plan is not None:
                await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.plan_id == s.capacity_plan))
                await db.execute(delete(TrainingPlanCourse).where(TrainingPlanCourse.plan_id == s.capacity_plan))
                await db.execute(delete(TrainingPlan).where(TrainingPlan.id == s.capacity_plan))
            if second_id is not None:
                await db.execute(delete(UserRole).where(UserRole.user_id == second_id))
                await db.execute(delete(User).where(User.id == second_id))
            await db.commit()


def portal_path(s):
    return f'/api/v1/my/training/catalog/{s.capacity_plan}/self-enroll'


async def observe_two_plan_waits(s, holder_pid, tasks):
    """兼容原版FK等待与修复后的计划取锁，均须实际被同一事务阻挡。"""
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text(
                # 第二个申请可能排在第一个申请后面，两者最终都在等同一个名额。
                "WITH RECURSIVE waiters(pid) AS ("
                " SELECT CAST(:holder AS integer) UNION "
                " SELECT a.pid FROM pg_stat_activity a JOIN waiters w ON w.pid = ANY(pg_blocking_pids(a.pid)) "
                " WHERE a.datname=current_database() AND a.wait_event_type='Lock') "
                "SELECT a.pid, a.query, :holder=ANY(pg_blocking_pids(a.pid)) AS direct "
                "FROM pg_stat_activity a JOIN waiters w ON w.pid=a.pid WHERE a.pid<>:holder"
            ), {'holder': holder_pid})).mappings().all()
        matched = []
        for row in rows:
            query = row['query'].lower()
            if re.search(r'\bfrom\s+"?training_plan"?\b', query) and 'for update' in query:
                matched.append((row['pid'], 'plan_for_update', bool(row['direct'])))
            elif re.search(r'\binsert\s+into\s+"?training_enrollment"?\b', query):
                matched.append((row['pid'], 'enrollment_insert_plan_fk', bool(row['direct'])))
        if len(matched) == 2:
            assert all(not task.done() for task in tasks)
            return matched
        if any(task.done() for task in tasks):
            raise AssertionError('两份报名没有同时等待指定计划，不能作为最后名额并发证据')
        await asyncio.sleep(.025)
    raise AssertionError('未观察到两份报名被计划事务实际阻挡')


def assert_one_new_enrollment(before, after, s, response, employee_id):
    expected = deepcopy(before)
    key = response.json()['enrollment_id']
    row = after['training_enrollment'][key]
    assert (row['plan_id'], row['employee_id'], row['status'], row['score']) == (
        s.capacity_plan, employee_id, 'enrolled', None)
    expected['training_enrollment'][key] = row
    assert after == expected


@pytest.mark.asyncio
async def test_employee_normal_last_place_and_retry_write_once(capacity_case):
    s = capacity_case
    before = await capacity_state(s)
    result = await s.worker.post(portal_path(s), json={})
    assert result.status_code == 201, result.text
    after = await capacity_state(s)
    assert_one_new_enrollment(before, after, s, result, s.people[0])
    retry = await s.worker.post(portal_path(s), json={})
    assert retry.status_code == 201 and retry.json()['idempotent'] is True
    assert retry.json()['enrollment_id'] == result.json()['enrollment_id']
    assert await capacity_state(s) == after


@pytest.mark.asyncio
@pytest.mark.parametrize('second_channel', ['portal', 'hr'])
async def test_two_normal_requests_cannot_both_take_last_place(capacity_case, second_channel):
    s = capacity_case
    before = await capacity_state(s)
    holder = s.factory()
    tasks = []
    try:
        await holder.begin()
        await holder.execute(select(TrainingPlan.id).where(TrainingPlan.id == s.capacity_plan).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        second_path = portal_path(s) if second_channel == 'portal' else (
            f'/api/v1/training/plans/{s.capacity_plan}/enroll?employee_id={s.people[1]}')
        tasks = [asyncio.create_task(s.worker.post(portal_path(s), json={})),
                 asyncio.create_task(s.capacity_second.post(second_path, json={}))]
        waits = await observe_two_plan_waits(s, holder_pid, tasks)
    finally:
        await holder.rollback()
        await holder.close()
        if tasks:
            responses = await asyncio.wait_for(asyncio.gather(*tasks), 30)
    after = await capacity_state(s)
    statuses = [response.status_code for response in responses]
    print(json.dumps(dict(proof='TRAINING_LAST_PLACE', second_channel=second_channel,
        holder_pid=holder_pid, waiters=waits, statuses=statuses,
        actual_two_database_waits=True,
        added_enrollments=len(set(after['training_enrollment']) - set(before['training_enrollment'])))))
    assert sorted(statuses) == [201, 404]
    winner = statuses.index(201)
    assert_one_new_enrollment(before, after, s, responses[winner], s.people[winner])


@pytest.mark.asyncio
async def test_employee_cannot_enroll_closed_training(capacity_case):
    s = capacity_case
    # closed为现有计划状态；这里只准备已经关闭的计划，不虚构关闭接口。
    async with s.factory() as db:
        row = await db.get(TrainingPlan, s.capacity_plan)
        row.status = 'closed'
        await db.commit()
    before = await capacity_state(s)
    result = await s.worker.post(portal_path(s), json={})
    assert result.status_code == 404
    assert await capacity_state(s) == before
