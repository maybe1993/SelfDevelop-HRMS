"""社保经办实际登记的区间衔接与重复办理；仅使用服务器隔离库。"""
import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.services.insurance import REQUIRED_KINDS
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_personnel_field_visibility import personnel_state  # noqa: F401


URL = '/api/v1/insurance/enrollments'


@pytest_asyncio.fixture
async def registration(personnel_state):
    s = personnel_state
    rates = [{'kind': kind, 'base_floor': '1000', 'base_ceiling': '10000', 'employee_rate': '0.01',
              'employer_rate': '0.02'} for kind in REQUIRED_KINDS]
    new = await s.a.post('/api/v1/insurance/policies', json={
        'policy': {'code': 'EN' + uuid4().hex[:12], 'name':'隔离登记政策', 'effective_from': '2026-01-01'},
        'rates': rates})
    assert new.status_code == 201
    s.test_policy = new.json()['policy_id']
    try:
        s.clerk = await role_login(s, ['insurance:read','insurance:write'], {'insurance:view_base': {'insurance':'visible'}})
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(EmployeeInsurance).where(EmployeeInsurance.policy_id == s.test_policy))
            await db.execute(delete(SiPolicyRate).where(SiPolicyRate.policy_id == s.test_policy))
            await db.execute(delete(SiPolicy).where(SiPolicy.id == s.test_policy))
            await db.commit()


async def register(s, start, client=None):
    return await (client or s.clerk).post(URL, json={'employee_id':s.eid, 'effective_from':start,
                                                     'policy_id':s.test_policy, 'declared_base':'4000'})


async def close(s, record, end):
    result = await s.clerk.post(f'{URL}/{record}/close', params={'effective_to':end})
    assert result.status_code == 200
    return result.json()


async def rows(s):
    async with s.factory() as db:
        records = await db.execute(select(EmployeeInsurance.__table__).where(EmployeeInsurance.employee_id == s.eid))
        return {row['id']:dict(row) for row in records.mappings()}


@pytest.mark.asyncio
async def test_future_enrollment_blocks_earlier_open_interval(registration):
    s = registration
    future = await register(s, '2027-04-01')
    assert future.status_code == 201
    original = await rows(s)
    for start in ['2027-01-01', '2027-04-01', '2027-05-01']:
        denied = await register(s, start)
        assert denied.status_code == 404 and '重叠' in denied.json()['message']
        assert await rows(s) == original


@pytest.mark.asyncio
async def test_closed_interval_and_next_first_day_can_meet_without_changing_history(registration):
    s = registration
    first = await register(s, '2027-01-01')
    assert first.status_code == 201
    first_id = first.json()['enrollment_id']
    assert (await close(s, first_id, '2027-04-01'))['idempotent'] is False
    old = await rows(s)
    assert (await register(s, '2027-03-31')).status_code == 404
    second = await register(s, '2027-04-01')
    assert second.status_code == 201
    assert (await close(s, first_id, '2027-04-01'))['idempotent'] is True
    after = await rows(s)
    assert len(after) == 2 and after[first_id] == old[first_id]
    assert after[second.json()['enrollment_id']]['effective_from'] == old[first_id]['effective_to']


@pytest.mark.asyncio
async def test_two_staff_submitting_the_same_open_interval_keep_one_record(registration):
    s = registration
    results = await asyncio.gather(register(s,'2027-02-01'), register(s,'2027-02-01',s.a))
    assert sorted(r.status_code for r in results) == [201,404]
    saved = next(r for r in results if r.status_code == 201)
    assert list(await rows(s)) == [saved.json()['enrollment_id']]


@pytest.mark.asyncio
async def test_disabled_policy_cannot_create_a_new_enrollment(registration):
    s = registration
    disabled = await s.a.put(f'/api/v1/insurance/policies/{s.test_policy}', json={'status':'disabled'})
    assert disabled.status_code == 200
    rejected = await register(s, '2027-02-01')
    assert rejected.status_code == 404 and '停用' in rejected.json()['message']
    assert not await rows(s)
