"""用正常登录核对商业保险登记、人员范围以及原缴费计算。"""
import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.models.insurance import SupplementalCoverage
from tests.test_contract_directory_read_real_role import contract_directory_reads, created  # noqa: F401
from tests.test_enrollment_period_registration import register, registration  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_personnel_field_visibility import personnel_state  # noqa: F401
from tests.rbac_client import patch_role
from tests.test_insurance_piecework_visibility import role_login

PATH = '/api/v1/insurance/supplemental-coverage'


@pytest.mark.asyncio
async def test_record_query_and_retry_preserve_employee_scope_and_contributions(registration):
    s = registration
    payload = dict(employee_id=s.eid, kind='团体意外险', insurer='合成保险公司', start_date='2027-02-01',
                   end_date='2028-01-31', request_id=str(uuid4()))
    def read(client, eid):
        return client.get(PATH, params={'employee_id': eid})
    async def contributions():
        response = await s.a.post('/api/v1/insurance/preview', params={'period': '2027-02'})
        assert response.status_code == 200
        return next(row for row in response.json() if row['employee_id'] == s.eid)
    try:
        registered = await register(s, '2027-01-01')
        assert registered.status_code == 201
        before = await contributions()
        assert before['ok']
        assert (await s.clerk.post(PATH, json={**payload, 'end_date': '2027-01-31'})).status_code == 422
        assert (await s.clerk.post(PATH, json={**payload, 'employee_premium': '20'})).status_code == 422
        both = await asyncio.gather(*[s.clerk.post(PATH, json=payload) for _ in range(2)])
        assert all(r.status_code == 200 for r in both)
        assert both[0].json() == both[1].json()
        assert (await read(s.clerk, s.eid)).json() == {'items':[both[0].json()], 'total':1}
        assert (await s.clerk.post(PATH, json={**payload, 'kind': '其他险种'})).status_code == 409
        assert (await read(s.clerk, s.other_eid)).status_code == 200
        narrowed = await patch_role(s.a, s.rid, {'data_scope_type': 'self'})
        assert narrowed.status_code == 200
        s.clerk, login = await s.login()
        assert login.status_code == 200
        assert (await read(s.clerk, s.eid)).json()['total'] == 1
        assert (await read(s.clerk, s.other_eid)).status_code == 404
        assert (await s.clerk.post(PATH, json={**payload, 'employee_id':s.other_eid})).status_code == 404
        reader = await role_login(s, ['insurance:read'], {})
        assert (await read(reader, s.eid)).json()['items'][0]['insurer'] == payload['insurer']
        assert (await reader.post(PATH, json=payload)).status_code == 403
        employee = await role_login(s, ['portal:access'], {})
        assert (await read(employee, s.eid)).status_code == 403
        assert await contributions() == before
    finally:
        async with s.factory() as db:
            await db.execute(delete(SupplementalCoverage).where(SupplementalCoverage.employee_id.in_([s.eid,s.other_eid])))
            await db.commit()


@pytest.mark.asyncio
async def test_department_insurance_clerk_records_coverage_for_a_colleague(contract_directory_reads):
    s = contract_directory_reads
    own, outside = s.cd_people
    colleague = (await created(s, '/hr/employees', {
        'employee_no': f'{s.cd_prefix}-COLLEAGUE', 'name': '商业保险合成同事',
        'department_id': s.cd_departments[0], 'position_id': s.cd_positions[0],
        'hire_date': s.cd_start,
    }))['id']
    s.cd_people.append(colleague)
    payload = {
        'employee_id': colleague, 'kind': '团体意外险', 'insurer': '部门合成保险公司',
        'start_date': '2027-01-01', 'end_date': '2027-12-31', 'request_id': str(uuid4()),
    }

    async def read(client, employee_id):
        return await client.get(PATH, params={'employee_id': employee_id})

    async def listed(client, employee_id, expected):
        response = await read(client, employee_id)
        assert response.status_code == 200, response.text
        assert response.json() == {'items': expected, 'total': len(expected)}

    try:
        foreign = await s.a.post(PATH, json={
            **payload, 'employee_id': outside, 'insurer': '外部门合成保险公司', 'request_id': str(uuid4()),
        })
        assert foreign.status_code == 200, foreign.text
        outside_before = foreign.json()
        await listed(s.a, outside, [outside_before])

        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
        clerk = await role_login(s, ['insurance:read', 'insurance:write'], {})
        assert (await clerk.get('/api/v1/auth/me')).json()['employee_id'] == own
        await listed(clerk, colleague, [])
        result = await clerk.post(PATH, json=payload)
        assert result.status_code == 200, result.text
        stored = result.json()
        assert stored == {'id': stored['id'], **{k: v for k, v in payload.items() if k != 'request_id'}}
        await listed(clerk, colleague, [stored])
        await listed(clerk, own, [])

        denied = await read(clerk, outside)
        assert denied.status_code == 404 and outside_before['insurer'] not in denied.text
        denied = await clerk.post(PATH, json={**payload, 'employee_id': outside, 'request_id': str(uuid4())})
        assert denied.status_code == 404, denied.text

        reader = await role_login(s, ['insurance:read'], {})
        assert reader.cookies['session_id'] != clerk.cookies['session_id']
        await listed(reader, colleague, [stored])
        assert (await read(reader, outside)).status_code == 404
        new_coverage = {**payload, 'request_id': str(uuid4())}
        assert (await reader.post(PATH, json=new_coverage)).status_code == 403

        employee = await role_login(s, ['portal:access'], {})
        assert (await read(employee, own)).status_code == 403
        assert (await employee.post(PATH, json={**new_coverage, 'employee_id': own})).status_code == 403

        observer, login = await s.login(is_admin=True)
        assert login.status_code == 200 and observer.cookies['session_id'] != s.a.cookies['session_id']
        await listed(observer, own, [])
        await listed(observer, colleague, [stored])
        await listed(observer, outside, [outside_before])
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(SupplementalCoverage).where(SupplementalCoverage.employee_id.in_(s.cd_people)))
