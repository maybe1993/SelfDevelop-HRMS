"""正常角色在部门档案指定负责人；新版派单采用同一份档案。"""
import pytest

from app.models.system import Employee, User
from app.services.approval_runtime import resolve_assignees
from tests.rbac_client import patch_role
from tests.test_flow_management_waiting_access import flow_writer
from tests.test_hs02_sessions import accounts


@pytest.mark.asyncio
async def test_hr_designates_and_clears_actual_department_leader(flow_writer):
    s = flow_writer
    role = await patch_role(s.admin, s.rid, {
        'permission_codes': ['department:read', 'department:update'], 'data_scope_type': 'company',
    })
    assert role.status_code == 200
    hr, login = await s.login()
    assert login.status_code == 200
    dept, _ = s.flow_departments
    applicant, leader = s.flow_people
    path = f'/api/v1/departments/{dept}/leader'
    rule = {'type': 'department_manager'}
    async with s.factory() as db:
        assert await resolve_assignees(db, rule, applicant) == []
    picked = await hr.get('/api/v1/staff-options/department-leader')
    assert picked.status_code == 200 and any(p['id'] == leader for p in picked.json()['items'])
    saved = await hr.patch(path, json={'expected_leader_id': None, 'leader_employee_id': leader})
    assert saved.status_code == 200, saved.text
    record = next(d for d in (await hr.get('/api/v1/departments')).json() if d['id'] == dept)
    assert record['leader_id'] == leader and record['leader_name'] and record['has_leader']
    assert record['leader_can_receive'] is True
    async with s.factory() as db:
        assert await resolve_assignees(db, rule, applicant) == [s.aid]
        person = await db.get(Employee, leader)
        person.status = 'resigned'
        await db.flush()
        assert await resolve_assignees(db, rule, applicant) == []
        await db.rollback()
        user = await db.get(User, s.aid)
        user.status = 'disabled'
        await db.flush()
        assert await resolve_assignees(db, rule, applicant) == []
        await db.rollback()
    stale = await hr.patch(path, json={'expected_leader_id': None, 'leader_employee_id': applicant})
    assert stale.status_code == 409
    assert (await hr.patch(path, json={'expected_leader_id': leader, 'leader_employee_id': None})).status_code == 200
    async with s.factory() as db:
        assert await resolve_assignees(db, rule, applicant) == []


@pytest.mark.asyncio
async def test_department_reader_sees_assignment_within_scope(flow_writer):
    s = flow_writer
    dept = s.flow_departments[0]
    leader = s.flow_people[1]
    path = f'/api/v1/departments/{dept}/leader'
    assert (await s.admin.patch(path, json={'expected_leader_id': None, 'leader_employee_id': leader})).status_code == 200
    assert (await patch_role(s.admin, s.rid, {'permission_codes': ['department:read'], 'data_scope_type': 'dept'})).status_code == 200
    reader, login = await s.login()
    assert login.status_code == 200
    row = next(d for d in (await reader.get('/api/v1/departments')).json() if d['id'] == dept)
    assert row['has_leader'] and row['leader_name'] is None and row['leader_id'] is None
    assert row['leader_can_receive'] is None
    assert (await reader.get('/api/v1/staff-options/department-leader')).status_code == 403
