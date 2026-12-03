"""用正常登录核对商业保险登记、人员范围以及原缴费计算。"""
import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.models.insurance import SupplementalCoverage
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
