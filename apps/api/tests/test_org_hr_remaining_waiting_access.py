"""组织、人事剩余入口的真实登录及数据库等待检查；仅在服务器临时库运行。"""
import asyncio
import json
from copy import deepcopy
from datetime import date, datetime, timezone
from uuid import uuid4

from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import delete, or_, select, text

from app.core.employment_dates import employment_day
from app.models.hr import Contract, LifecycleEvent, PersonnelProfile, TransferRecord
from app.models.system import Department, Employee, Position
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401 - 注册真实登录夹具
from tests.test_training_write_access import training_writer, wait_for_holder


OPERATIONS = (
    'department_create', 'department_update', 'position_create', 'employee_create',
    'profile_update', 'employee_transfer', 'contract_create', 'contract_renew',
    'contract_terminate',
)
PERMISSIONS = ['department:read', 'department:create', 'department:update',
               'employee:read', 'employee:write']
FULL_PERSONNEL = {code: {'personnel': 'visible'} for code in (
    'employee:view_contact', 'employee:view_identity', 'employee:view_dates',
    'employee:view_other_sensitive',
)}


@pytest_asyncio.fixture
async def org_hr_writer(training_writer):
    s = training_writer
    s.org_hr_prefix = 'OH-' + uuid4().hex[:12]
    async with s.factory() as db:
        dept = Department(code=s.org_hr_prefix + '-D', name='组织人事专用合成部门',
                          level=1, sort_no=7, status='active')
        db.add(dept)
        await db.flush()
        dept.path = f'/{dept.id}/'
        position = Position(code=s.org_hr_prefix + '-P', name='原合成岗位',
                            department_id=dept.id, level=2, status='active')
        db.add(position)
        await db.flush()
        employee = Employee(employee_no=s.org_hr_prefix + '-E', name='组织人事专用合成员工',
                            department_id=dept.id, position_id=position.id, status='active',
                            hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
        db.add(employee)
        await db.flush()
        profile = PersonnelProfile(employee_id=employee.id, phone='13800001111',
                                   remark='保留原档案合成备注', previous_employer='原合成单位')
        contract = Contract(employee_id=employee.id, contract_no=s.org_hr_prefix + '-C',
                            contract_type='fixed_term', contract_category='labor',
                            start_date=date(2026, 1, 1), end_date=date(2030, 12, 31),
                            renewal_count=0, terminated=False, remark='保留原合同合成备注')
        db.add_all([profile, contract])
        await db.commit()
        s.org_hr_department, s.org_hr_position = dept.id, position.id
        s.org_hr_employee, s.org_hr_profile, s.org_hr_contract = employee.id, profile.id, contract.id
    try:
        roles = await s.admin.get('/api/v1/rbac/roles')
        assert roles.status_code == 200
        old = next(row for row in roles.json() if row['id'] == s.rid)
        configured = await patch_role(s.admin, s.rid, dict(
            permission_codes=PERMISSIONS, data_scope_type='company',
            field_visibility=FULL_PERSONNEL, expected_field_visibility=old['field_visibility']))
        assert configured.status_code == 200
        s.org_hr_worker, logged_in = await s.login()
        assert logged_in.status_code == 200
        yield s
    finally:
        async with s.factory() as db:
            ids = select(Employee.id).where(Employee.employee_no.startswith(s.org_hr_prefix))
            for model in (TransferRecord, LifecycleEvent, PersonnelProfile, Contract):
                await db.execute(delete(model).where(model.employee_id.in_(ids)))
            await db.execute(delete(Employee).where(Employee.employee_no.startswith(s.org_hr_prefix)))
            await db.execute(delete(Position).where(Position.code.startswith(s.org_hr_prefix)))
            # 先删新增下级，避免部门的 RESTRICT 关联影响清理。
            await db.execute(delete(Department).where(
                Department.code.startswith(s.org_hr_prefix), Department.id != s.org_hr_department))
            await db.execute(delete(Department).where(Department.id == s.org_hr_department))
            await db.commit()


async def records(s):
    """包括关联原资料的每一列；账号/角色更改不混入业务快照。"""
    async with s.factory() as db:
        employee_ids = select(Employee.id).where(or_(
            Employee.id.in_(s.people), Employee.employee_no.startswith(s.org_hr_prefix)))
        clauses = {
            Department: or_(Department.id.in_(s.departments), Department.code.startswith(s.org_hr_prefix)),
            Position: Position.code.startswith(s.org_hr_prefix),
            Employee: Employee.id.in_(employee_ids),
            PersonnelProfile: PersonnelProfile.employee_id.in_(employee_ids),
            Contract: Contract.employee_id.in_(employee_ids),
            LifecycleEvent: LifecycleEvent.employee_id.in_(employee_ids),
            TransferRecord: TransferRecord.employee_id.in_(employee_ids),
        }
        result = {}
        for model, clause in clauses.items():
            rows = (await db.scalars(select(model).where(clause).order_by(model.id))).all()
            result[model.__tablename__] = {
                row.id: {column.name: deepcopy(getattr(row, column.name))
                         for column in model.__table__.columns} for row in rows}
        return result


def request_case(s, operation):
    prefix, employee = s.org_hr_prefix, s.org_hr_employee
    if operation == 'department_create':
        return 'POST', '/api/v1/departments', dict(
            code=prefix + '-NEW-D', name='新增合成部门', parent_id=s.org_hr_department, sort_no=9), Department, s.org_hr_department
    if operation == 'department_update':
        return 'PATCH', f'/api/v1/departments/{s.org_hr_department}', dict(
            name='本次核对后的部门名称', sort_no=8), Department, s.org_hr_department
    if operation == 'position_create':
        return 'POST', '/api/v1/hr/positions', dict(
            code=prefix + '-NEW-P', name='新增合成岗位', level=3,
            department_id=s.org_hr_department), Department, s.org_hr_department
    if operation == 'employee_create':
        return 'POST', '/api/v1/hr/employees', dict(
            employee_no=prefix + '-NEW-E', name='新增合成员工', hire_date='2026-12-01',
            department_id=s.org_hr_department, position_id=s.org_hr_position,
            phone='13800002222', id_card='310101199001012345'), Department, s.org_hr_department
    if operation == 'profile_update':
        return 'PUT', f'/api/v1/hr/employees/{employee}/profile', dict(
            phone='13800003333', remark='本次核对后的档案备注'), PersonnelProfile, s.org_hr_profile
    if operation == 'employee_transfer':
        return 'POST', f'/api/v1/hr/employees/{employee}/lifecycle', dict(
            action='transfer', effective_date='2026-12-01', department_id=s.departments[1],
            reason='本次合成调动依据'), Employee, employee
    if operation == 'contract_create':
        return 'POST', f'/api/v1/hr/contracts?employee_id={employee}', dict(
            contract_no=prefix + '-NEW-C', start_date='2031-01-01', end_date='2032-12-31',
            signed_date='2030-12-15', probation_months=0), Employee, employee
    if operation == 'contract_renew':
        # 续签只新增合同，不更新旧合同；等待员工外键才覆盖真实写入点。
        return 'POST', f'/api/v1/hr/contracts/{s.org_hr_contract}/renew', dict(
            start_date='2031-01-01', end_date='2032-12-31', signed_date='2030-12-15',
            probation_months=0, remark='本次合成续签依据'), Employee, employee
    assert operation == 'contract_terminate'
    return 'POST', f'/api/v1/hr/contracts/{s.org_hr_contract}/terminate', dict(
        remark='本次合成解除依据'), Contract, s.org_hr_contract


def added_row(before, after, model, values):
    """新记录所有列都核对；仅编号和实际保存时间由数据库生成。"""
    table = model.__tablename__
    new_ids = set(after[table]) - set(before[table])
    assert len(new_ids) == 1
    row = after[table][new_ids.pop()]
    expected = {column.name: None for column in model.__table__.columns}
    for key in ('id', 'created_at', 'updated_at'):
        assert isinstance(row[key], int if key == 'id' else datetime)
        expected[key] = row[key]
    expected.update(values)
    assert row == expected
    return row


def assert_normal_save(s, operation, payload, before, after, today):
    expected = deepcopy(before)

    def changed(model, row_id, fields):
        table = model.__tablename__
        expected[table][row_id].update(fields)
        expected[table][row_id]['updated_at'] = after[table][row_id]['updated_at']
        assert after[table][row_id]['updated_at'] >= before[table][row_id]['updated_at']

    def add(model, values):
        row = added_row(before, after, model, values)
        expected[model.__tablename__][row['id']] = row
        return row

    if operation == 'department_create':
        rows = set(after['department']) - set(before['department'])
        assert len(rows) == 1
        row_id = next(iter(rows))
        add(Department, {**payload, 'level': 2, 'status': 'active',
                         'path': f'/{s.org_hr_department}/{row_id}/'})
    elif operation == 'department_update':
        changed(Department, s.org_hr_department, payload)
    elif operation == 'position_create':
        add(Position, {**payload, 'status': 'active'})
    elif operation == 'employee_create':
        ids = set(after['employee']) - set(before['employee'])
        assert len(ids) == 1
        hire_date = after['employee'][next(iter(ids))]['hire_date']
        assert isinstance(hire_date, datetime) and employment_day(hire_date) == date(2026, 12, 1)
        employee = add(Employee, dict(employee_no=payload['employee_no'], name=payload['name'],
            department_id=s.org_hr_department, position_id=s.org_hr_position, hire_date=hire_date,
            status='probation', version=1))
        add(PersonnelProfile, dict(employee_id=employee['id'], phone=payload['phone'], id_card=payload['id_card']))
        add(LifecycleEvent, dict(employee_id=employee['id'], action='hire', status_before='',
            status_after='probation', effective_date=date(2026, 12, 1),
            department_after=s.org_hr_department, position_after=s.org_hr_position, operated_by=s.people[0]))
    elif operation == 'profile_update':
        changed(PersonnelProfile, s.org_hr_profile, payload)
    elif operation == 'employee_transfer':
        changed(Employee, s.org_hr_employee, dict(department_id=s.departments[1]))
        common = dict(employee_id=s.org_hr_employee, effective_date=date(2026, 12, 1),
            department_before=s.org_hr_department, department_after=s.departments[1],
            position_before=s.org_hr_position, position_after=s.org_hr_position,
            reason=payload['reason'], operated_by=s.people[0])
        add(LifecycleEvent, dict(**common, action='transfer', status_before='active', status_after='active'))
        add(TransferRecord, dict(**common, transfer_type='transfer'))
    elif operation in ('contract_create', 'contract_renew'):
        renewing = operation == 'contract_renew'
        add(Contract, dict(employee_id=s.org_hr_employee,
            contract_no=s.org_hr_prefix + ('-C-R1' if renewing else '-NEW-C'),
            contract_type='fixed_term', contract_category='labor_renewal' if renewing else 'labor',
            start_date=date(2031, 1, 1), end_date=date(2032, 12, 31), signed_date=date(2030, 12, 15),
            probation_months=0, renewal_count=1 if renewing else 0, terminated=False,
            remark=payload.get('remark')))
    else:
        assert operation == 'contract_terminate'
        changed(Contract, s.org_hr_contract, dict(terminated=True, terminated_date=today, remark=payload['remark']))
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize('change', ('none', 'permission', 'scope'))
async def test_org_hr_remaining_writes_recheck_after_database_wait(org_hr_writer, operation, change):
    s = org_hr_writer
    before = await records(s)
    method, path, payload, blocker_model, blocker_id = request_case(s, operation)
    holder = s.factory()
    await holder.begin()
    await holder.execute(select(blocker_model.id).where(blocker_model.id == blocker_id).with_for_update())
    pid = await holder.scalar(text('SELECT pg_backend_pid()'))
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    pending = asyncio.create_task(s.org_hr_worker.request(method, path, json=payload))
    try:
        # 只接受 PostgreSQL 确认由当前独立事务造成的等待。
        await wait_for_holder(s, pid, pending)
        if change == 'permission':
            result = await patch_role(s.admin, s.rid, dict(permission_codes=['department:read', 'employee:read']))
            assert result.status_code == 200
        elif change == 'scope':
            result = await patch_role(s.admin, s.rid, dict(data_scope_type='self'))
            assert result.status_code == 200
    finally:
        await holder.rollback()
        await holder.close()
        response = await asyncio.wait_for(pending, 30)
    after = await records(s)
    print(json.dumps(dict(proof='ORG_HR_WAIT_ACCESS', operation=operation, change=change,
        status=response.status_code, original_records_unchanged=after == before)))
    normal_status = 201 if operation in ('department_create', 'position_create', 'employee_create',
                                       'contract_create', 'contract_renew') else 200
    assert response.status_code == (normal_status if change == 'none' else 401)
    if change != 'none':
        assert after == before
    else:
        assert_normal_save(s, operation, payload, before, after, today)
