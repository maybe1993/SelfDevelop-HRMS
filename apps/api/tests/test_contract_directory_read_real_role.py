"""真实角色读取合同、职位和部门；不增加合同字段分类或部门共享规则。"""
from copy import deepcopy
from datetime import date, timedelta
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.contract_effect import ContractManualChange
from app.models.hr import Contract, LifecycleEvent, PersonnelProfile
from app.models.system import Department, Employee, Position
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login

ROOT = '/api/v1'
FULL = {'employee:view_dates': {'personnel': 'visible', 'organization': 'visible'},
        'employee:view_other_sensitive': {'personnel': 'visible'}}
MODELS = (Department, Position, Employee, Contract, LifecycleEvent, PersonnelProfile)


async def created(s, path, body, params=None):
    response = await s.a.post(ROOT + path, json=body, params=params)
    assert response.status_code == 201
    return response.json()


async def source_state(s):
    async with s.factory() as db:
        result = {}
        for model in MODELS:
            rows = (await db.scalars(select(model).order_by(model.id))).all()
            result[model.__tablename__] = [{column.name: deepcopy(getattr(row, column.name))
                for column in model.__table__.columns} for row in rows]
        return result


@pytest_asyncio.fixture
async def contract_directory_reads(accounts):
    s = accounts
    s.a, response = await s.login(is_admin=True)
    assert response.status_code == 200
    s.cd_prefix = 'CD-' + uuid4().hex[:12]
    s.cd_departments, s.cd_positions, s.cd_people, s.cd_contracts = [], [], [], []
    s.cd_end = (date.today() + timedelta(days=10)).isoformat()
    s.cd_start = (date.today() - timedelta(days=90)).isoformat()
    try:
        for index in range(2):
            department = await created(s, '/departments', dict(
                code=f'{s.cd_prefix}-D{index}', name=f'目录合同隔离部门{index}'))
            s.cd_departments.append(department['id'])
            position = await created(s, '/hr/positions', dict(
                code=f'{s.cd_prefix}-P{index}', name=f'目录合同隔离职位{index}',
                department_id=department['id'], level=index + 1))
            s.cd_positions.append(position['id'])
            employee = await created(s, '/hr/employees', dict(
                employee_no=f'{s.cd_prefix}-E{index}', name=f'目录合同隔离员工{index}',
                department_id=department['id'], position_id=position['id'], hire_date=s.cd_start))
            s.cd_people.append(employee['id'])
            contract = await created(s, '/hr/contracts', dict(
                contract_no=f'{s.cd_prefix}-C{index}', contract_type='fixed_term',
                contract_category='labor', start_date=s.cd_start, end_date=s.cd_end,
                signed_date=s.cd_start, probation_months=1), {'employee_id': employee['id']})
            s.cd_contracts.append(contract['id'])
        assert (await patch_user(s.a, s.uid, {'employee_id': s.cd_people[0]})).status_code == 200
        yield s
    finally:
        assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200
        async with s.factory() as db:
            await db.execute(delete(ContractManualChange).where(ContractManualChange.contract_id.in_(s.cd_contracts)))
            for model in (Contract, LifecycleEvent, PersonnelProfile):
                await db.execute(delete(model).where(model.employee_id.in_(s.cd_people)))
            await db.execute(delete(Employee).where(Employee.id.in_(s.cd_people)))
            await db.execute(delete(Position).where(Position.id.in_(s.cd_positions)))
            await db.execute(delete(Department).where(Department.id.in_(s.cd_departments)))
            await db.commit()


async def directory_reader(s, mode):
    scope = mode if mode in ('self', 'dept') else 'company'
    assert (await patch_role(s.a, s.rid, {'data_scope_type': scope})).status_code == 200
    permissions = ['portal:access'] if mode == 'no_function' else ['employee:read', 'department:read']
    policy = {} if mode == 'hidden_personal_fields' else FULL
    reader = await role_login(s, permissions, policy)
    me = await reader.get(ROOT + '/auth/me')
    assert me.status_code == 200 and me.json()['user_id'] == s.uid
    assert me.json()['employee_id'] == s.cd_people[0] and not me.json()['is_super']
    assert reader.cookies.get('session_id')
    return reader


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['company', 'self', 'dept', 'no_function', 'hidden_personal_fields'])
async def test_actual_contracts_and_directories_follow_existing_function_and_scope(contract_directory_reads, mode):
    s = contract_directory_reads
    endpoints = {
        'positions': ('/hr/positions', {}),
        'departments': ('/departments', {}),
        'contracts': ('/hr/contracts', {'keyword': s.cd_prefix, 'page_size': 100}),
        'expiring_contracts': ('/hr/contracts/expiring', {'warn_days': 30}),
    }
    originals = {}
    for name, (path, params) in endpoints.items():
        response = await s.a.get(ROOT + path, params=params)
        assert response.status_code == 200
        originals[name] = response.json()
    assert set(s.cd_positions) <= {row['id'] for row in originals['positions']}
    assert set(s.cd_departments) <= {row['id'] for row in originals['departments']}
    assert originals['contracts']['total'] == 2
    assert {row['id'] for row in originals['contracts']['items']} == set(s.cd_contracts)
    actual_warnings = {row['employee_id'] for row in originals['expiring_contracts']
                       if row['contract_no'].startswith(s.cd_prefix)}
    assert actual_warnings == set(s.cd_people)
    before = await source_state(s)
    reader = await directory_reader(s, mode)
    for name, (path, params) in endpoints.items():
        response = await reader.get(ROOT + path, params=params)
        expected = 403 if mode == 'no_function' else 200
        print(json.dumps(dict(proof='CONTRACT_DIRECTORY_REAL_COOKIE_READ', mode=mode,
            endpoint=name, actual_resource_confirmed=True, status=response.status_code, expected=expected)))
        assert response.status_code == expected
        if expected == 403:
            continue
        data = response.json()
        if name == 'positions':
            # 职位按原设计是公司目录；仅本人/本部门不删除其他部门职位。
            assert data == originals[name]
        elif name == 'departments':
            expected_ids = set(s.cd_departments) if mode not in ('self', 'dept') else (
                {s.cd_departments[0]} if mode == 'dept' else set())
            assert expected_ids == {row['id'] for row in data if row['id'] in s.cd_departments}
            if mode == 'self':
                assert data == []
            elif mode == 'dept':
                assert {row['id'] for row in data} == {s.cd_departments[0]}
            else:
                assert data == originals[name]
        else:
            values = data['items'] if name == 'contracts' else data
            expected_people = {s.cd_people[0]} if mode in ('self', 'dept') else set(s.cd_people)
            selected = [row for row in values if row['contract_no'].startswith(s.cd_prefix)]
            assert {row['employee_id'] for row in selected} == expected_people
            if mode in ('self', 'dept'):
                assert {row['employee_id'] for row in values} == {s.cd_people[0]}
            if name == 'contracts':
                assert data['total'] == len(expected_people)
                for row in selected:
                    assert row['start_date'] == row['signed_date'] == s.cd_start
                    assert row['end_date'] == s.cd_end and row['contract_category'] == 'labor'
                    assert row['probation_months'] == 1 and not row['terminated']
            else:
                for row in selected:
                    assert row['end_date'] == s.cd_end and row['status'] == 'expiring'
                    assert 8 <= row['days_left'] <= 10
            # 本轮不把合同日期自动归入生日/入离职日期或员工备注显示类别。
            originals_rows = originals[name]['items'] if name == 'contracts' else originals[name]
            lookup = {row['contract_no']: row for row in originals_rows}
            assert all(row == lookup[row['contract_no']] for row in selected)
    assert await source_state(s) == before


@pytest.mark.asyncio
async def test_department_and_personnel_function_permissions_are_independent(contract_directory_reads):
    s = contract_directory_reads
    before = await source_state(s)
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
    personnel = await role_login(s, ['employee:read'], FULL)
    assert (await personnel.get(ROOT + '/departments')).status_code == 403
    for path in ('/hr/positions', '/hr/contracts', '/hr/contracts/expiring'):
        assert (await personnel.get(ROOT + path)).status_code == 200
    directory = await role_login(s, ['department:read'], FULL)
    response = await directory.get(ROOT + '/departments')
    assert response.status_code == 200 and set(s.cd_departments) <= {row['id'] for row in response.json()}
    for path in ('/hr/positions', '/hr/contracts', '/hr/contracts/expiring'):
        assert (await directory.get(ROOT + path)).status_code == 403
    assert await source_state(s) == before


@pytest.mark.asyncio
async def test_contract_directory_and_warning_list_use_same_business_day(contract_directory_reads, monkeypatch):
    s = contract_directory_reads
    reader = await directory_reader(s, 'company')
    expiry = date.fromisoformat(s.cd_end)
    for days_left, expected in [(31, 'active'), (30, 'expiring'), (0, 'expiring'), (-1, 'expired')]:
        today = expiry - timedelta(days=days_left)
        monkeypatch.setattr('app.api.hr.contract_today', lambda: today)
        result = await reader.get(ROOT + '/hr/contracts',
                                  params={'keyword': s.cd_prefix, 'status': expected,
                                          'page_size': 1, 'page': 2})
        assert result.status_code == 200
        data = result.json()
        assert data['total'] == 2 and len(data['items']) == 1
        row = data['items'][0]
        assert (row['id'], row['days_left'], row['status']) == (s.cd_contracts[0], days_left, expected)
        warnings = await reader.get(ROOT + '/hr/contracts/expiring', params={'warn_days': 30})
        assert warnings.status_code == 200
        scoped = [w for w in warnings.json() if w['contract_no'] == row['contract_no']]
        assert [w['status'] for w in scoped] == ([] if days_left > 30 else [expected])
    still_upcoming = await reader.get(ROOT + '/hr/contracts',
                                      params={'keyword': s.cd_prefix, 'status': 'expiring'})
    assert still_upcoming.json() == {'total': 0, 'items': []}
