"""真实部门及下级角色的合法操作对照；不替换登录，也不修改原27项等待检查。"""
import json
from copy import deepcopy
from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.hr import LifecycleEvent, TransferRecord
from app.models.system import Department, Employee
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_org_hr_remaining_waiting_access import org_hr_writer, records, added_row


@pytest_asyncio.fixture
async def department_tree_writer(org_hr_writer):
    s = org_hr_writer
    async with s.factory() as db:
        parent = await db.get(Department, s.departments[0])
        child = await db.get(Department, s.org_hr_department)
        actor = await db.get(Employee, s.people[0])
        actor_before = dict(department_id=actor.department_id, updated_at=actor.updated_at)
        parent_before = dict(path=parent.path, updated_at=parent.updated_at)
        original_events = {
            model: set((await db.scalars(select(model.id).where(model.employee_id == actor.id))).all())
            for model in (LifecycleEvent, TransferRecord)
        }
        parent.path = f'/{parent.id}/'
        child.parent_id, child.level = parent.id, 2
        child.path = f'/{parent.id}/{child.id}/'
        # 独立下属也先在父部门，便于核对与本人相同的合法调动。
        employee = await db.get(Employee, s.org_hr_employee)
        employee.department_id = parent.id
        await db.commit()
    try:
        result = await patch_role(s.admin, s.rid, dict(data_scope_type='dept_and_children'))
        assert result.status_code == 200
        s.department_tree_worker, result = await s.login()
        assert result.status_code == 200
        yield s
    finally:
        # 先清本次本人调动，恢复基础员工；再交父夹具删除临时子部门。
        async with s.factory() as db:
            for model, original_ids in original_events.items():
                await db.execute(delete(model).where(
                    model.employee_id == s.people[0], model.id.not_in(original_ids)))
            actor = await db.get(Employee, s.people[0])
            for key, value in actor_before.items():
                setattr(actor, key, value)
            parent = await db.get(Department, s.departments[0])
            for key, value in parent_before.items():
                setattr(parent, key, value)
            await db.commit()
            await db.refresh(actor)
            await db.refresh(parent)
            assert {key: getattr(actor, key) for key in actor_before} == actor_before
            assert {key: getattr(parent, key) for key in parent_before} == parent_before
            for model, original_ids in original_events.items():
                assert set((await db.scalars(select(model.id).where(
                    model.employee_id == s.people[0]))).all()) == original_ids


@pytest.mark.asyncio
@pytest.mark.parametrize('target', ('self', 'subordinate'))
async def test_department_and_children_role_can_transfer_from_parent_to_child(department_tree_writer, target):
    s = department_tree_writer
    employee_id = s.people[0] if target == 'self' else s.org_hr_employee
    before = await records(s)
    original = before['employee'][employee_id]
    assert original['department_id'] == s.departments[0]
    payload = dict(action='transfer', effective_date='2026-12-01',
                   department_id=s.org_hr_department, reason='父部门到已授权子部门的合成调动')
    response = await s.department_tree_worker.post(
        f'/api/v1/hr/employees/{employee_id}/lifecycle', json=payload)
    after = await records(s)
    print(json.dumps(dict(proof='ORG_HR_AUTHORIZED_DEPARTMENT_MOVE', operation='transfer',
                         target=target, status=response.status_code)))
    assert response.status_code == 200
    expected = deepcopy(before)
    expected['employee'][employee_id].update(department_id=s.org_hr_department,
                                           updated_at=after['employee'][employee_id]['updated_at'])
    assert after['employee'][employee_id]['updated_at'] >= original['updated_at']
    common = dict(employee_id=employee_id, effective_date=date(2026, 12, 1),
        department_before=s.departments[0], department_after=s.org_hr_department,
        position_before=original['position_id'], position_after=original['position_id'],
        reason=payload['reason'], operated_by=s.people[0])
    for model, values in (
        (LifecycleEvent, dict(**common, action='transfer', status_before='active', status_after='active')),
        (TransferRecord, dict(**common, transfer_type='transfer')),
    ):
        row = added_row(before, after, model, values)
        expected[model.__tablename__][row['id']] = row
    assert after == expected


@pytest.mark.asyncio
async def test_department_and_children_role_can_create_under_authorized_child(department_tree_writer):
    s = department_tree_writer
    before = await records(s)
    payload = dict(code=s.org_hr_prefix + '-CHILD', name='授权子部门下新增的合成部门',
                   parent_id=s.org_hr_department, sort_no=4)
    response = await s.department_tree_worker.post('/api/v1/departments', json=payload)
    after = await records(s)
    print(json.dumps(dict(proof='ORG_HR_AUTHORIZED_DEPARTMENT_MOVE',
                         operation='department_create', status=response.status_code)))
    assert response.status_code == 201
    ids = set(after['department']) - set(before['department'])
    assert len(ids) == 1
    row_id = next(iter(ids))
    row = added_row(before, after, Department, dict(**payload, level=3, status='active',
        path=f'/{s.departments[0]}/{s.org_hr_department}/{row_id}/'))
    expected = deepcopy(before)
    expected['department'][row['id']] = row
    assert after == expected
