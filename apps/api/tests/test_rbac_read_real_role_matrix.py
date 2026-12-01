"""账号管理读取：真实角色和登录；全公司管理权限与普通人员范围分别核对。"""
from copy import deepcopy
import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import app
from app.models.system import DataScopeRule, Department, Employee, Permission, Role, RolePermission, User, UserRole
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer, login_role


PATHS = [
    '/rbac/permissions', '/rbac/field-visibility-catalog', '/rbac/roles',
    '/rbac/users', '/rbac/data-scopes', '/rbac/employees', '/rbac/departments',
]
MODELS = (Department, Employee, User, Role, Permission, RolePermission, UserRole, DataScopeRule)


async def state(s):
    async with s.factory() as db:
        return {model.__tablename__: [deepcopy(dict(row)) for row in
            (await db.execute(select(model.__table__).order_by(*model.__table__.primary_key.columns))).mappings()]
            for model in MODELS}


def no_password_fields(value):
    if isinstance(value, dict):
        assert not {'password', 'password_hash', 'reset_password', 'failed_attempts', 'locked_until'} & set(value)
        for child in value.values():
            no_password_fields(child)
    elif isinstance(value, list):
        for child in value:
            no_password_fields(child)


@pytest.mark.asyncio
@pytest.mark.parametrize('permission', [None, 'employee:read', 'system:rbac'],
                         ids=['signed-in-no-management', 'personnel-reader', 'account-manager'])
async def test_management_gets_require_explicit_role_and_me_is_own_identity(training_writer, permission):
    s = training_writer
    reader = await login_role(s, [] if permission is None else [permission], 'self')
    before = await state(s)
    me = await reader.get('/api/v1/auth/me')
    assert me.status_code == 200
    body = me.json()
    assert body['user_id'] == s.uid and body['employee_id'] == s.people[0]
    assert body['is_super'] is False and body['data_scope_unrestricted'] is False
    assert set(body['permissions']) == (set() if permission is None else {permission})
    no_password_fields(body)
    results = {}
    for path in PATHS:
        response = await reader.get('/api/v1' + path, params={'page_size': 200})
        expected = 200 if permission == 'system:rbac' else 403
        assert response.status_code == expected, path
        results[path] = response.status_code
        no_password_fields(response.json())
        if expected != 200:
            continue
        data = response.json()
        if path == '/rbac/permissions':
            assert any(row['code'] == 'system:rbac' for row in data)
        elif path == '/rbac/field-visibility-catalog':
            assert any(row['code'] == 'payroll:view_amount' for row in data)
        elif path == '/rbac/roles':
            own = next(row for row in data if row['id'] == s.rid)
            assert own['permission_codes'] == ['system:rbac'] and own['data_scope_type'] == 'self'
        elif path == '/rbac/users':
            own = next(row for row in data['items'] if row['id'] == s.uid)
            assert own['employee_id'] == s.people[0]
            assert any(row['id'] == s.aid for row in data['items'])
        elif path == '/rbac/data-scopes':
            assert {row['value'] for row in data} == {'company', 'dept_and_children', 'dept', 'dept_custom', 'self'}
        elif path == '/rbac/employees':
            # 该权限明确用于全公司账号关联，不冒充普通员工资料的范围过滤。
            assert set(s.people) <= {row['id'] for row in data['items']}
            assert all(set(row) == {'id', 'employee_no', 'name'} for row in data['items'])
        elif path == '/rbac/departments':
            assert set(s.departments) <= {row['id'] for row in data}
            assert all(set(row) == {'id', 'name'} for row in data)
    assert await state(s) == before
    print('RBAC_READ_ROLE_MATRIX ' + json.dumps(dict(
        role_case=permission or 'none', real_cookie=True, own_me=True,
        management_statuses=results, source_rows_unchanged=True,
        management_is_explicit_company_function=permission == 'system:rbac')))


@pytest.mark.asyncio
async def test_management_gets_and_me_reject_missing_cookie_on_existing_resources(training_writer):
    s = training_writer
    for path in PATHS:
        assert (await s.admin.get('/api/v1' + path)).status_code == 200
    before = await state(s)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as visitor:
        for path in ['/auth/me', *PATHS]:
            response = await visitor.get('/api/v1' + path)
            assert response.status_code == 401, path
            no_password_fields(response.json())
    assert await state(s) == before
