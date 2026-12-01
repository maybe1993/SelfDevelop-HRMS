"""读取权限补验：正常角色、真实登录、已存在资料；仅由服务器统一执行。"""
from copy import deepcopy
import json
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import OutingRule, OvertimeRule
from app.models.rule_version import AttendanceRuleVersion
from app.models.system import DataScopeRule, Role, RolePermission, UserRole
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer, login_role
from tests.rbac_client import patch_role, patch_user


async def saved_rows(s, model, ids):
    async with s.factory() as db:
        rows = (await db.scalars(select(model).where(model.id.in_(ids)).order_by(model.id))).all()
        return [{c.name: deepcopy(getattr(row, c.name)) for c in model.__table__.columns} for row in rows]


@pytest.mark.asyncio
async def test_outing_settings_read_keeps_whole_person_scope(training_writer):
    s = training_writer
    path = '/api/v1/attendance/settings/outing-rules'
    ids = []
    try:
        # 全部通过正常管理入口创建，混合配置不得拆成只剩可见员工的半份。
        for kind, people in [('employee', [s.people[0]]), ('employee', [s.people[1]]),
                             ('employee', [s.people[2]]), ('employee', [s.people[0], s.people[2]]), ('all', [])]:
            response = await s.admin.post(path, json=dict(name='读取范围合成'+uuid4().hex[:10],
                kind='outing', scope_type=kind, scope_values=people))
            assert response.status_code == 201
            ids.append(response.json()['id'])
        before = await saved_rows(s, OutingRule, ids)
        for scope, expected in [('company', set(ids)), ('self', {ids[0]}), ('dept', set(ids[:2]))]:
            reader = await login_role(s, ['attendance:read'], scope)
            response = await reader.get(path)
            assert response.status_code == 200
            rows = {row['id']: row for row in response.json() if row['id'] in ids}
            assert set(rows) == expected
            for row in rows.values():
                original = next(item for item in before if item['id'] == row['id'])
                assert row['name'] == original['name'] and row['scope_type'] == original['scope_type']
                assert row['scope_values'] == json.loads(original['scope_values'] or '[]')
        denied = await login_role(s, ['employee:read'])
        assert (await denied.get(path)).status_code == 403
        assert await saved_rows(s, OutingRule, ids) == before
    finally:
        async with s.factory() as db:
            await db.execute(delete(OutingRule).where(OutingRule.id.in_(ids)))
            await db.commit()


@pytest.mark.asyncio
async def test_existing_rule_version_read_requires_company_manager(training_writer):
    s = training_writer
    root = '/api/v1/attendance/rule-versions'
    source_id = version_id = None
    try:
        created = await s.admin.post('/api/v1/attendance/overtime-rules', json=dict(
            code='read_'+uuid4().hex[:16], name='读取权限合成规则', rule_type='workday',
            scope_type='employee', scope_values=[s.people[0]]))
        assert created.status_code == 201
        source_id = created.json()['id']
        source_path = f'{root}/sources/{source_id}'
        source = await s.admin.get(source_path)
        assert source.status_code == 200
        created = await s.admin.post(root, json=dict(source_id=source_id,
            expected_digest=source.json()['digest'], effective_from='2026-12-01', effective_to='2026-12-31'))
        assert created.status_code == 201
        version_id = created.json()['id']
        before = (await saved_rows(s, OvertimeRule, [source_id]),
                  await saved_rows(s, AttendanceRuleVersion, [version_id]))
        manager = await login_role(s, ['attendance:overtime_rule_manage'])
        response = await manager.get(root)
        assert response.status_code == 200
        row = next(row for row in response.json() if row['id'] == version_id)
        assert row['source_id'] == source_id and row['digest'] == created.json()['digest']
        response = await manager.get(source_path)
        assert response.status_code == 200 and response.json()['digest'] == source.json()['digest']
        # 两次拒绝都针对上面已经正常200回读的真实来源与版本，不采用未知编号。
        limited = await login_role(s, ['attendance:overtime_rule_manage'], 'self')
        for path in [root, source_path]:
            assert (await limited.get(path)).status_code == 404
        readonly = await login_role(s, ['attendance:read'])
        for path in [root, source_path]:
            assert (await readonly.get(path)).status_code == 403
        assert (await saved_rows(s, OvertimeRule, [source_id]),
                await saved_rows(s, AttendanceRuleVersion, [version_id])) == before
    finally:
        async with s.factory() as db:
            if version_id is not None:
                await db.execute(delete(AttendanceRuleVersion).where(AttendanceRuleVersion.id == version_id))
            if source_id is not None:
                await db.execute(delete(OvertimeRule).where(OvertimeRule.id == source_id))
            await db.commit()


@pytest.mark.asyncio
async def test_staff_option_read_combines_real_roles_without_granting_function(training_writer):
    s = training_writer
    path = '/api/v1/staff-options/attendance'
    extra = None
    try:
        reader = await login_role(s, ['attendance:read'], 'self')
        response = await reader.get(path)
        assert response.status_code == 200
        assert response.json()['total'] == 1 and {r['id'] for r in response.json()['items']} == {s.people[0]}
        created = await s.admin.post('/api/v1/rbac/roles', json=dict(code='read_union_'+uuid4().hex[:12],
            name='合成读取范围角色', data_scope_type='dept_custom', department_ids=[s.departments[1]], permission_codes=[]))
        assert created.status_code == 201
        extra = created.json()['id']
        assert (await patch_user(s.admin, s.uid, dict(role_ids=[s.rid, extra]))).status_code == 200
        combined, response = await s.login()
        assert response.status_code == 200
        response = await combined.get(path)
        assert response.status_code == 200
        body = response.json()
        assert body['total'] == 2 and {row['id'] for row in body['items']} == {s.people[0], s.people[2]}
        assert all(set(row) == {'id', 'employee_no', 'name'} for row in body['items'])
        assert (await patch_role(s.admin, s.rid, dict(permission_codes=['portal:access']))).status_code == 200
        denied, response = await s.login()
        assert response.status_code == 200 and (await denied.get(path)).status_code == 403
        assert (await patch_role(s.admin, s.rid, dict(permission_codes=['attendance:read']))).status_code == 200
        assert (await patch_role(s.admin, extra, dict(status='disabled'))).status_code == 200
        narrowed, response = await s.login()
        assert response.status_code == 200
        response = await narrowed.get(path)
        assert response.status_code == 200 and response.json()['total'] == 1
        assert {row['id'] for row in response.json()['items']} == {s.people[0]}
    finally:
        if extra is not None:
            assert (await patch_user(s.admin, s.uid, dict(role_ids=[s.rid]))).status_code == 200
            async with s.factory() as db:
                await db.execute(delete(UserRole).where(UserRole.role_id == extra))
                await db.execute(delete(RolePermission).where(RolePermission.role_id == extra))
                await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id == extra))
                await db.execute(delete(Role).where(Role.id == extra))
                await db.commit()
