"""经办人正常调部门后，薪资写入应按当前范围核对；仅服务器运行。"""
import asyncio
import json
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.annual_payment import AnnualBalanceEvent, AnnualPaymentPlan, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.hr import LifecycleEvent, SalaryProfile, TransferRecord
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, TaxLedger
from app.models.system import DataScopeRule, Employee, Role, RolePermission, User, UserRole
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_actor_department_waiting_access import assert_transfer_only, department_case_state
from tests.test_training_write_access import training_writer, wait_for_holder


YEAR = 2027
FULL = {'payroll:view_amount': {'payroll': 'visible'}}
PERMISSIONS = ['payroll:read', 'salary:write']
EXTRA_MODELS = (
    SalaryProfile, AnnualPaymentPlan, AnnualPayrollRecord, AnnualBalanceEvent,
    AnnualRecoveryRegistration, AnnualRecoveryEvent, PayrollTask, PayrollDetail,
    PayrollDetailItem, PayrollAdjustment, TaxLedger, PayslipIssue,
    Role, RolePermission, DataScopeRule, UserRole,
)


def profile_url(employee):
    return f'/api/v1/hr/employees/{employee}/salary-profiles'


def plan_url(employee):
    return f'/api/v1/hr/employees/{employee}/annual-payment-plans?year={YEAR}'


async def history(client, path):
    response = await client.get(path)
    assert response.status_code == 200, response.status_code
    value = response.json()
    assert len(value['configuration_token']) == 64
    return value


async def source_state(s):
    # 已通过的培训样本负责人员、部门调动和培训来源；追加所有薪资来源及角色原字段。
    result = await department_case_state(s)
    async with s.factory() as db:
        for model in EXTRA_MODELS:
            keys = list(model.__table__.primary_key.columns)
            rows = (await db.scalars(select(model).order_by(*keys))).all()
            result[model.__tablename__] = {
                row.id if len(keys) == 1 and keys[0].name == 'id'
                else tuple(getattr(row, key.name) for key in keys):
                {column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns}
                for row in rows}
    return result


@pytest_asyncio.fixture
async def salary_department_writer(training_writer):
    s = training_writer
    s.sa_reason = '薪资经办部门范围合成-' + uuid4().hex[:16]
    s.sa_original = None
    try:
        roles = await s.admin.get('/api/v1/rbac/roles')
        assert roles.status_code == 200
        current = next(row for row in roles.json() if row['id'] == s.rid)
        changed = await patch_role(s.admin, s.rid, dict(
            permission_codes=PERMISSIONS, data_scope_type='dept', field_visibility=FULL,
            expected_field_visibility=current['field_visibility']))
        assert changed.status_code == 200
        s.sa_worker, response = await s.login()
        assert response.status_code == 200 and s.sa_worker.cookies.get('session_id')
        me = await s.sa_worker.get('/api/v1/auth/me')
        assert me.status_code == 200 and not me.json()['is_super']
        assert me.json()['employee_id'] == s.people[0] != s.people[1]
        assert set(me.json()['permissions']) == set(PERMISSIONS)
        assert not me.json()['data_scope_unrestricted']
        s.sa_original = await source_state(s)
        assert not any(row['employee_id'] in s.people for row in s.sa_original['salary_profile'].values())
        assert not any(row['employee_id'] in s.people for row in s.sa_original['payroll_annual_plan'].values())
        for employee in s.people:
            before = await history(s.admin, profile_url(employee))
            saved = await s.admin.put(f'/api/v1/hr/employees/{employee}/salary-profile', json=dict(
                expected_configuration_token=before['configuration_token'], effective_from='2026-01-01',
                monthly_salary=None, annual_salary='120000', annual_payout_mode='monthly', monthly_payout_ratio='1'))
            assert saved.status_code == 200
            before = await history(s.admin, plan_url(employee))
            saved = await s.admin.post(plan_url(employee), json=dict(
                expected_configuration_token=before['configuration_token'], month_ratios=[dict(month=12, ratio='1')],
                reason='部门范围核对的原年度计划'))
            assert saved.status_code == 201
        target = s.people[1]
        own = await history(s.sa_worker, profile_url(target))
        assert own['total'] == 1 and Decimal(own['items'][0]['annual_salary']) == Decimal('120000')
        assert (await s.sa_worker.get(profile_url(s.people[2]))).status_code == 404
        assert (await history(s.sa_worker, plan_url(target)))['amounts_hidden'] is False
        yield s
    finally:
        async with s.factory() as db:
            for model in (AnnualPaymentPlan, SalaryProfile):
                await db.execute(delete(model).where(model.employee_id.in_(s.people)))
            for model in (LifecycleEvent, TransferRecord):
                await db.execute(delete(model).where(
                    model.employee_id == s.people[0], model.reason == s.sa_reason))
            if s.sa_original is not None:
                original = s.sa_original['employee'][s.people[0]]
                actor = await db.get(Employee, s.people[0])
                actor.department_id, actor.updated_at = original['department_id'], original['updated_at']
            await db.commit()
        if s.sa_original is not None:
            assert await source_state(s) == s.sa_original, '清理后原来源及角色字段未完整恢复'


def assert_normal_save(s, operation, payload, response, before, after, salary_values):
    expected = deepcopy(before)
    table = 'salary_profile' if operation == 'profile' else 'payroll_annual_plan'
    new_ids = set(after[table]) - set(before[table])
    assert len(new_ids) == 1 and response.json()['id'] in new_ids
    key = next(iter(new_ids))
    row = after[table][key]
    assert isinstance(row['created_at'], datetime) and row['created_at'].tzinfo is not None
    if operation == 'profile':
        assert isinstance(row['updated_at'], datetime) and row['updated_at'].tzinfo is not None
        assert row == dict(id=key, employee_id=s.people[1], effective_from=date(2027, 1, 1),
            monthly_salary=None, annual_salary=Decimal('144000'), annual_payout_mode='monthly',
            monthly_payout_ratio=Decimal('1'), currency='CNY', status='active', remark=None,
            created_at=row['created_at'], updated_at=row['updated_at'])
    else:
        assert row == dict(id=key, employee_id=s.people[1], year=YEAR, version=2,
            month_ratios=[dict(month=6, ratio='0.4'), dict(month=12, ratio='0.6')],
            # 这位员工没有原任期待核对的计划，本次也未提交原任期确认。
            salary_profiles=salary_values, opening_balance=None, prior_reviews=None,
            reason=payload['reason'], created_by=s.uid,
            digest=row['digest'], created_at=row['created_at'])
        assert len(row['digest']) == 64
    expected[table][key] = row
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['profile', 'annual_plan'])
@pytest.mark.parametrize('change', ['none', 'transfer_actor'])
async def test_salary_writes_use_current_actor_department_after_target_wait(salary_department_writer, operation, change):
    s = salary_department_writer
    actor, target = s.people[:2]
    worker = s.sa_worker
    cookie = worker.cookies.get('session_id')
    async with s.factory() as db:
        original_version = await db.scalar(select(User.session_version).where(User.id == s.uid))
    salary_history = await history(worker, profile_url(target))
    plan_history = await history(worker, plan_url(target))
    if operation == 'profile':
        method, path = 'PUT', f'/api/v1/hr/employees/{target}/salary-profile'
        payload = dict(expected_configuration_token=salary_history['configuration_token'],
            effective_from='2027-01-01', monthly_salary=None, annual_salary='144000',
            annual_payout_mode='monthly', monthly_payout_ratio='1')
    else:
        method, path = 'POST', plan_url(target)
        payload = dict(expected_configuration_token=plan_history['configuration_token'],
            month_ratios=[dict(month=6, ratio='0.4'), dict(month=12, ratio='0.6')],
            reason='正常部门范围核对后的新年度计划')
    before = await source_state(s)
    transferred = before
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        await holder.execute(select(Employee.id).where(Employee.id == target).with_for_update())
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(worker.request(method, path, json=payload))
        try:
            await wait_for_holder(s, holder_pid, pending)
            if change == 'transfer_actor':
                moved = await s.admin.post(f'/api/v1/hr/employees/{actor}/lifecycle', json=dict(
                    action='transfer', effective_date='2026-12-01', department_id=s.departments[1], reason=s.sa_reason))
                assert moved.status_code == 200
                transferred = await source_state(s)
                assert_transfer_only(s, before, transferred, s.sa_reason)
            current = await worker.get('/api/v1/auth/me')
            assert current.status_code == 200, '正常调动使旧登录失效，本项不能证明当前部门范围'
            assert worker.cookies.get('session_id') == cookie
            async with s.factory() as db:
                user = await db.get(User, s.uid)
                assert user.session_version == original_version and user.employee_id == actor
            new_target = await worker.get(profile_url(target))
            new_foreign = await worker.get(profile_url(s.people[2]))
            assert (new_target.status_code, new_foreign.status_code) == (
                (404, 200) if change == 'transfer_actor' else (200, 404))
            # 正常调动只改变经办范围，不使目标档案或计划凭据变旧。
            assert (await history(s.admin, profile_url(target)))['configuration_token'] == salary_history['configuration_token']
            assert (await history(s.admin, plan_url(target)))['configuration_token'] == plan_history['configuration_token']
            assert not pending.done()
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await source_state(s)
        print(json.dumps(dict(proof='SALARY_CURRENT_ACTOR_DEPARTMENT', operation=operation, change=change,
            status=response.status_code, original_cookie_still_valid=True, session_version_unchanged=True,
            actor_binding_unchanged=True, fresh_request_target_status=new_target.status_code,
            fresh_request_new_department_status=new_foreign.status_code,
            salary_and_plans_unchanged=all(after[table] == transferred[table]
                for table in ('salary_profile', 'payroll_annual_plan')))))
        if change == 'transfer_actor':
            assert response.status_code == 404
            assert after == transferred
        else:
            assert response.status_code == (200 if operation == 'profile' else 201)
            assert_normal_save(s, operation, payload, response, before, after, salary_history['items'])
            current = await history(s.admin, profile_url(target) if operation == 'profile' else plan_url(target))
            assert current['total'] == 2 and current['items'][0]['id'] == response.json()['id']
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            try:
                await asyncio.wait_for(asyncio.shield(pending), 30)
            except Exception:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
