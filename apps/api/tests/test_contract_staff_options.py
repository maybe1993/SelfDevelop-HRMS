"""核对普通人事管理员从合同名单中为第 201 位员工签订合同。"""
import pytest
from sqlalchemy import delete

from app.models.hr import Contract
from app.models.system import Employee
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts
from tests.test_contract_directory_read_real_role import contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_contract_staff_pages_match_creation_right_and_department(contract_directory_reads):
    s = contract_directory_reads
    url = '/api/v1/staff-options/contract'
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    assert (await (await role_login(s, ['employee:read'], {})).get(url)).status_code == 403
    assert (await (await role_login(s, ['training:write'], {})).get(url)).status_code == 403
    hr = await role_login(s, ['employee:read', 'employee:write'], {})
    created = []
    try:
        async with s.factory.begin() as db:
            new = [Employee(employee_no=f'{s.cd_prefix}-B{i}', name=f'合同隔离验证人员{i}',
                            department_id=s.cd_departments[0], status='active') for i in range(200)]
            db.add_all(new)
            await db.flush()
            created = [e.id for e in new]
        pages = []
        for page in (1, 2):
            response = await hr.get(url, params={'page': page, 'page_size': 200})
            assert response.status_code == 200
            data = response.json()
            assert data['total'] == 201
            pages.append(data['items'])
        assert list(map(len, pages)) == [200, 1]
        options = pages[0] + pages[1]
        assert all(set(row) == {'id', 'employee_no', 'name'} for row in options)
        assert [row['id'] for row in options] == sorted([*created, s.cd_people[0]])
        assert s.cd_people[1] not in [row['id'] for row in options]
        selected = pages[1][0]
        body = {'contract_no': s.cd_prefix + '-NEW', 'contract_type': 'fixed_term', 'contract_category': 'labor',
                'start_date': s.cd_start, 'end_date': s.cd_end}
        outside = await hr.post('/api/v1/hr/contracts', params={'employee_id': s.cd_people[1]}, json=body)
        assert outside.status_code == 404
        saved = await hr.post('/api/v1/hr/contracts', params={'employee_id': selected['id']}, json=body)
        assert saved.status_code == 201, saved.text
        async with s.factory() as db:
            assert (await db.get(Contract, saved.json()['id'])).employee_id == selected['id']
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(Contract).where(Contract.employee_id.in_(created)))
            await db.execute(delete(Employee).where(Employee.id.in_(created)))
