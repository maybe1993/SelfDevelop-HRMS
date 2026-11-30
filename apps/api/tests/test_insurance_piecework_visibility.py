from tests.rbac_client import patch_role
"""普通角色真实登录核对社保和计件；本批不代表工资等其余入口已完成。"""
from datetime import date
from decimal import Decimal
import pytest
from sqlalchemy import select
from app.models.insurance import EmployeeInsurance
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_piecework import piecework_state, submit, approve, payload, counts, ROOT


async def role_login(s, permissions, policy):
    roles = (await s.a.get('/api/v1/rbac/roles')).json()
    previous = next(row['field_visibility'] for row in roles if row['id'] == s.rid)
    r = await patch_role(s.a, s.rid, {
        'permission_codes': permissions, 'field_visibility': policy,
        'expected_field_visibility': previous})
    assert r.status_code == 200
    client, r = await s.login()
    assert r.status_code == 200
    assert not (await client.get('/api/v1/auth/me')).json()['is_super']
    return client


@pytest.mark.asyncio
async def test_insurance_nested_results_hidden_grant_revoke_and_no_blind_write(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        enrollment = await db.scalar(select(EmployeeInsurance).where(EmployeeInsurance.employee_id == s.eid))
        original = (enrollment.id, enrollment.declared_base, enrollment.effective_from, enrollment.effective_to)
        policy_id = enrollment.policy_id
    permissions = ['insurance:read', 'insurance:write']
    reader = await role_login(s, permissions, {})
    rows = (await reader.get('/api/v1/insurance/enrollments', params={'employee_id': s.eid})).json()
    assert len(rows) == 1 and rows[0]['declared_base'] == '***' and rows[0]['amounts_hidden']
    rows = (await reader.post('/api/v1/insurance/preview', params={'period': '2026-11'})).json()
    row = next(r for r in rows if r['employee_id'] == s.eid)
    assert row['ok'] and row['base_used'] == row['employee_total'] == row['employer_total'] == '***'
    assert set(row['items'].values()) == {'***'}
    denied = await reader.post('/api/v1/insurance/enrollments', json={
        'employee_id': s.eid, 'policy_id': policy_id, 'effective_from': '2027-01-01', 'declared_base': '6000'})
    assert denied.status_code == 403 and '核对' in denied.json()['message']
    async with s.factory() as db:
        enrollment = await db.get(EmployeeInsurance, original[0])
        assert (enrollment.id, enrollment.declared_base, enrollment.effective_from, enrollment.effective_to) == original
        assert len((await db.scalars(select(EmployeeInsurance).where(EmployeeInsurance.employee_id == s.eid))).all()) == 1
    visible = await role_login(s, permissions, {'insurance:view_base': {'insurance': 'visible'}})
    assert (await reader.get('/api/v1/insurance/enrollments')).status_code == 401
    rows = (await visible.get('/api/v1/insurance/enrollments', params={'employee_id': s.eid})).json()
    assert Decimal(rows[0]['declared_base']) == original[1]
    # 审批入口的显示许可不得带到社保页面。
    hidden = await role_login(s, permissions, {'insurance:view_base': {'approval': 'visible'}})
    assert (await visible.get('/api/v1/insurance/enrollments')).status_code == 401
    rows = (await hidden.get('/api/v1/insurance/enrollments', params={'employee_id': s.eid})).json()
    assert rows[0]['declared_base'] == '***'


@pytest.mark.asyncio
async def test_piecework_all_history_hidden_writes_refused_personal_access_preserved(piecework_state):
    s = piecework_state
    vid = await submit(s)
    assert (await approve(s, vid)).status_code == 200
    before = await counts(s)
    permissions = ['portal:access', 'payroll:piecework_read', 'payroll:piecework_write', 'payroll:piecework_review']
    reader = await role_login(s, permissions, {})
    detail = (await reader.get(f'{ROOT}/versions/{vid}')).json()
    assert detail['amount'] == detail['reason'] == detail['review']['reason'] == '***'
    assert all(set(line.values()) == {'***'} for line in detail['lines'])
    sheet_id = detail['sheet_id']
    for path, params in [(ROOT+'/sheets', {'period': '2026-11'}), (f'{ROOT}/sheets/{sheet_id}/versions', {})]:
        rows = (await reader.get(path, params=params)).json()
        assert rows['items'] and all(row['amount'] == row['reason'] == '***' for row in rows['items'])
    assert (await reader.post(ROOT+'/batches', json=payload(s))).status_code == 403
    assert (await reader.post(f'{ROOT}/versions/{vid}/review', json={'action': 'approved', 'reason': '合成核对'})).status_code == 403
    assert await counts(s) == before
    own = (await reader.get(ROOT+'/my', params={'period': '2026-11'})).json()['item']
    assert Decimal(own['amount']) > 0 and Decimal(own['lines'][0]['unit_price']) > 0
    visible = await role_login(s, permissions, {'payroll:view_amount': {'piecework': 'visible'}})
    assert (await reader.get(f'{ROOT}/versions/{vid}')).status_code == 401
    detail = (await visible.get(f'{ROOT}/versions/{vid}')).json()
    assert detail['amount'] == own['amount'] and detail['lines'] == own['lines']
    # 只有显示许可，仍不能访问管理页。
    no_function = await role_login(s, ['portal:access'], {'payroll:view_amount': {'piecework': 'visible'}})
    assert (await no_function.get(f'{ROOT}/versions/{vid}')).status_code == 403
