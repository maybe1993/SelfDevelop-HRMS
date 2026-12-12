"""隔离库的密码规则管理、撤权回读与员工改密补验。"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.session import invalidate_sessions_for_users
from app.models.password_policy import PasswordPolicy
from app.models.system import DataScopeRule, Department, Employee, User, UserRole
from tests.rbac_client import patch_role, post_account
from tests.test_company_password_rules import ADMIN_RULE, CHANGE, DEFAULT, GOOD, RULE, USERS, USER_RULE, login_new
from tests.test_hs02_sessions import accounts  # noqa: F401


@pytest_asyncio.fixture
async def password_lifecycle(accounts):
    sample = accounts
    sample.admin, login = await sample.login(is_admin=True)
    assert login.status_code == 200
    async with sample.factory.begin() as db:
        assert await db.get(PasswordPolicy, 1) is None
        department = Department(code=uuid4().hex[:16], name='隔离密码规则管理部门', status='active', level=1)
        db.add(department)
        await db.flush()
        sample.department_id = department.id
        employee = Employee(employee_no='POL-LIFE-' + uuid4().hex[:12], name='隔离密码规则员工',
                            department_id=department.id, status='active',
                            hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
        db.add(employee)
        await db.flush()
        sample.employee_id = employee.id
    sample.policy_written = False
    sample.new_user_ids = []
    try:
        yield sample
    finally:
        async with sample.factory.begin() as db:
            if sample.new_user_ids:
                await db.execute(delete(UserRole).where(UserRole.user_id.in_(sample.new_user_ids)))
                await db.execute(delete(User).where(User.id.in_(sample.new_user_ids)))
            if sample.policy_written:
                await db.execute(delete(PasswordPolicy).where(PasswordPolicy.id == 1))
            await db.execute(delete(DataScopeRule).where(
                DataScopeRule.role_id == sample.rid, DataScopeRule.target_department_id == sample.department_id,
            ))
            await db.execute(delete(Employee).where(Employee.id == sample.employee_id))
            await db.execute(delete(Department).where(Department.id == sample.department_id))
        if sample.new_user_ids:
            await invalidate_sessions_for_users(sample.redis, sample.new_user_ids)


async def stored_rule(sample):
    async with sample.factory() as db:
        query = select(PasswordPolicy.__table__).where(PasswordPolicy.id == 1)
        return (await db.execute(query)).mappings().one_or_none()


async def set_rule(sample, manager):
    changed = await manager.put(ADMIN_RULE, json=RULE)
    sample.policy_written = changed.status_code == 200
    assert changed.status_code == 200, changed.text
    assert changed.json() == dict(enabled=True, min_length=14, min_types=4, version=1)
    return changed.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('scope', ['company', 'dept_custom'])
async def test_password_rule_management_follows_explicit_role_grant_and_session_revocation(password_lifecycle, scope):
    sample = password_lifecycle
    role = dict(data_scope_type=scope, permission_codes=['system:rbac'])
    if scope == 'dept_custom':
        role['department_ids'] = [sample.department_id]
    granted = await patch_role(sample.admin, sample.rid, role)
    assert granted.status_code == 200, granted.text
    manager, login = await sample.login()
    assert login.status_code == 200
    old_session = manager.cookies['session_id']
    identity = (await manager.get('/api/v1/auth/me')).json()
    assert not identity['is_super'] and identity['permissions'] == ['system:rbac']
    assert identity['data_scope_unrestricted'] is (scope == 'company')
    assert (await manager.get(ADMIN_RULE)).json() == DEFAULT
    saved = await set_rule(sample, manager)
    before = await stored_rule(sample)
    assert {key: before[key] for key in saved} == saved

    revoked = await patch_role(sample.admin, sample.rid, {'permission_codes': ['employee:read']})
    assert revoked.status_code == 200, revoked.text
    next_rule = dict(enabled=False, min_length=16, min_types=3, expected_version=saved['version'])
    assert (await manager.put(ADMIN_RULE, json=next_rule)).status_code == 401
    assert (await manager.get(ADMIN_RULE)).status_code == 401
    reader, login = await sample.login()
    assert login.status_code == 200 and reader.cookies['session_id'] != old_session
    assert (await reader.get('/api/v1/auth/me')).json()['permissions'] == ['employee:read']
    assert (await reader.get(ADMIN_RULE)).status_code == 403
    denied = await reader.put(ADMIN_RULE, json=next_rule)
    assert denied.status_code == 403 and denied.json()['permission'] == 'system:rbac'
    assert (await reader.get(USER_RULE)).json() == saved

    independent, login = await sample.login(is_admin=True)
    assert login.status_code == 200 and independent.cookies['session_id'] != sample.admin.cookies['session_id']
    readback = await independent.get(ADMIN_RULE)
    assert readback.status_code == 200 and readback.json() == saved
    assert await stored_rule(sample) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('account_kind', ['existing', 'new'])
async def test_employee_can_replace_password_under_live_policy_in_normal_or_first_login_flow(password_lifecycle, account_kind):
    sample = password_lifecycle
    has_initial_password = account_kind == 'new'
    if not has_initial_password:
        existing, login = await sample.login()
        assert login.status_code == 200 and not login.json()['must_change_password']
        assert (await existing.get(USER_RULE)).json() == DEFAULT
    saved = await set_rule(sample, sample.admin)
    before = await stored_rule(sample)

    if has_initial_password:
        username = 'pol-change-' + uuid4().hex[:12]
        portal_only = await patch_role(sample.admin, sample.rid, {'permission_codes': ['portal:access']})
        assert portal_only.status_code == 200, portal_only.text
        response = await post_account(sample.admin, USERS, {
            'username': username, 'password': GOOD, 'employee_id': sample.employee_id, 'role_ids': [sample.rid],
        })
        assert response.status_code == 201
        sample.new_user_ids.append(response.json()['id'])
        current_password = GOOD
        worker, login = await login_new(sample, username, current_password)
    else:
        current_password = sample.password
        worker, login = await sample.login()
        assert (await existing.get('/api/v1/auth/me')).status_code == 200
    assert login.status_code == 200 and login.json()['must_change_password'] is has_initial_password
    assert (await worker.get(USER_RULE)).json() == saved

    replacement = GOOD + '3'
    changed = await worker.post(CHANGE, json={'old_password': current_password, 'new_password': replacement})
    assert changed.status_code == 200
    assert (await worker.get('/api/v1/auth/me')).status_code == 401
    if has_initial_password:
        fresh, login = await login_new(sample, username, replacement)
    else:
        assert (await existing.get('/api/v1/auth/me')).status_code == 401
        fresh, login = await sample.login(pw=replacement)
    assert login.status_code == 200 and not login.json()['must_change_password']
    assert (await fresh.get(USER_RULE)).json() == saved
    if has_initial_password:
        identity = (await fresh.get('/api/v1/auth/me')).json()
        assert identity['employee_id'] == sample.employee_id and identity['permissions'] == ['portal:access']
    assert await stored_rule(sample) == before
