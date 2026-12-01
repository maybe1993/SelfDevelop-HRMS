"""用普通员工和经办的正常登录，核对员工中心的个人缴费。"""
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.insurance import EmployeeInsurance
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_insurance_piecework_visibility import role_login

PATH = '/api/v1/my/insurance-coverage'


@pytest_asyncio.fixture
async def self_read_account(payroll_transactions):
    s = payroll_transactions
    account = await s.a.get(f'/api/v1/rbac/users?user_id={s.uid}')
    assert account.status_code == 200
    original = account.json()['items'][0]['employee_id']
    assert (await patch_user(s.a, s.uid, {'employee_id': s.eid})).status_code == 200
    try:
        yield s
    finally:
        restore = {'clear_employee': True} if original is None else {'employee_id': original}
        assert (await patch_user(s.a, s.uid, restore)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize('manager', [False, True])
async def test_employee_self_view_is_bound_to_current_person_and_month(self_read_account, manager):
    s = self_read_account
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company' if manager else 'self'})).status_code == 200
    reader = await role_login(s, ['portal:access', 'insurance:read'] if manager else ['portal:access'], {})
    data = await reader.get(PATH, params={'effective_month': '2026-11'})
    assert data.status_code == 200
    row = data.json()
    assert row['effective_month'] == '2026-11' and all(x['status']=='active' for x in row['coverage'].values())
    assert set(row) == {'effective_month','coverage','si_employee','hf_employee'}
    assert all(x.get('declared_base') in (None,'***') and x.get('base_used') in (None,'***') for x in row['coverage'].values())
    assert Decimal(row['si_employee']) == 500 and Decimal(row['hf_employee']) == 100
    staff = await reader.get('/api/v1/staff-options/insurance-coverage')
    assert staff.status_code == (200 if manager else 403)
    if manager:
        people = await reader.get('/api/v1/insurance/enrollments', params={'employee_id': s.eid})
        assert people.status_code == 200 and people.json()[0]['declared_base'] == '***'
    else:
        assert (await reader.get('/api/v1/insurance/enrollments')).status_code == 403
    early = await reader.get(PATH, params={'effective_month': '2025-12'})
    assert early.status_code == 200 and all(x['status']=='missing' for x in early.json()['coverage'].values())
    assert early.json()['si_employee'] is None and early.json()['hf_employee'] is None


@pytest.mark.asyncio
async def test_employee_insurance_exclusive_end_and_period_checks(self_read_account):
    s = self_read_account
    async with s.factory() as db:
        enrollment = await db.scalar(select(EmployeeInsurance.id).where(EmployeeInsurance.employee_id == s.eid))
    ended = await s.a.post(f'/api/v1/insurance/enrollments/{enrollment}/close', params={'effective_to': '2026-12-31'})
    assert ended.status_code == 200
    reader = await role_login(s, ['portal:access'], {'insurance:view_base': {'insurance':'visible'}})
    current = (await reader.get(PATH, params={'effective_month': '2026-11'})).json()
    assert all(Decimal(x['declared_base']) == Decimal(x['base_used']) == 10000 for x in current['coverage'].values())
    assert (await reader.get(PATH, params={'effective_month': '2026-12'})).json()['coverage']['si']['status'] == 'missing'
    invalid = await reader.get(PATH, params={'effective_month': '2026-13'})
    assert invalid.status_code == 422 and invalid.json()['message']
    admin_view_only = await role_login(s, ['insurance:read'], {'insurance:view_base': {'insurance':'visible'}})
    assert (await admin_view_only.get(PATH, params={'effective_month': '2026-11'})).status_code == 403
