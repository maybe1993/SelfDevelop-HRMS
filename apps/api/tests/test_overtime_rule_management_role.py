"""使用普通角色和正常登录核对加班规则设置。"""
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.models.attendance import OvertimeRule
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer, login_role  # noqa: F401


RULES = '/api/v1/attendance/overtime-rules'
MANAGE = 'attendance:overtime_rule_manage'


@pytest.mark.asyncio
async def test_rule_manager_only_sees_complete_scope_and_can_maintain_own_rules(training_writer):
    s = training_writer
    codes = 'otrole_' + uuid4().hex[:10]
    def body(label, ids):
        return dict(name='加班设置核对', code=codes+label, scope_type='employee',
                    scope_values=ids, rule_type='workday')
    try:
        own, other = s.people[0], s.people[2]
        for suffix, employees in [('other', [other]), ('mixed', [other, own]), ('empty', [])]:
            assert (await s.admin.post(RULES, json=body(suffix, employees))).status_code == 201
        worker = await login_role(s, [MANAGE], 'self')
        response = await worker.post(RULES, json=body('own', [own]))
        assert response.status_code == 201
        rule_id = response.json()['id']
        response = await worker.get(RULES)
        assert response.status_code == 200
        scoped = [row for row in response.json() if row['code'].startswith(codes)]
        assert [(r['id'], r['scope_values'], r['can_manage']) for r in scoped] == [(rule_id,[own],True)]
        path = f'{RULES}/{rule_id}'
        assert (await worker.put(path, json={**body('own',[own]), 'name':'已核对规则'})).status_code == 200
        assert (await worker.delete(path)).status_code == 200
        assert (await worker.post(path+'/enable')).status_code == 200
        for url in ['/api/v1/attendance/settings/selector-options','/api/v1/staff-options/attendance',
                    '/api/v1/attendance/settings/capabilities']:
            assert (await worker.get(url)).status_code == 200
        reader = await login_role(s, ['attendance:read','attendance:write'], 'company')
        response = await reader.get(RULES)
        assert response.status_code == 200
        rows = [row for row in response.json() if row['code'].startswith(codes)]
        assert len(rows) == 4 and all(row['can_manage'] is False for row in rows)
        assert (await reader.put(path, json=body('own', [own]))).status_code == 403
        assert (await reader.get('/api/v1/attendance/rule-versions')).status_code == 403
        response = await s.admin.get(RULES)
        assert response.status_code == 200
        final = next(row for row in response.json() if row['id'] == rule_id)
        assert final['name'] == '已核对规则' and final['status'] == 'active'
    finally:
        async with s.factory() as db:
            await db.execute(delete(OvertimeRule).where(OvertimeRule.code.startswith(codes)))
            await db.commit()
