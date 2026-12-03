"""Actual hire sessions and independent readback of textual employee numbers."""
import asyncio
from datetime import date
import re
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.hr import LifecycleEvent
from app.models.system import Employee
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login

URL = '/api/v1/hr/employees'
DATE_FIELDS = {'employee:view_dates':{'personnel':'visible'}}


@pytest_asyncio.fixture
async def hire_numbers(contract_directory_reads):
    s = contract_directory_reads
    s.writer = await role_login(s, ['employee:read','employee:write'], DATE_FIELDS)
    s.hire_names = []
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            ids = select(Employee.id).where(Employee.name.in_(s.hire_names))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(ids)))
            await db.execute(delete(Employee).where(Employee.name.in_(s.hire_names)))


def hire_payload(s, number=None):
    name = '工号核对-' + uuid4().hex[:12]
    s.hire_names.append(name)
    result = dict(name=name, hire_date=date.today().isoformat(), department_id=s.cd_departments[0],
                  position_id=s.cd_positions[0])
    if number is not None:
        result['employee_no'] = number
    return result


async def next_sequence(s):
    async with s.factory() as db:
        numbers = (await db.scalars(select(Employee.employee_no))).all()
    return max((int(number[1:]) for number in numbers if re.fullmatch(r'E[0-9]{4}', number)), default=0) + 1


async def actual(s):
    async with s.factory() as db:
        rows = (await db.execute(select(Employee.employee_no, LifecycleEvent.action)
                                 .join(LifecycleEvent, LifecycleEvent.employee_id == Employee.id)
                                 .where(Employee.name.in_(s.hire_names)))).all()
    return [tuple(row) for row in rows]


@pytest.mark.asyncio
async def test_manual_leading_zeros_and_two_concurrent_automatic_hires(hire_numbers):
    s = hire_numbers
    original_next = await next_sequence(s)
    manual_number = '00' + str(int(uuid4().hex[:10], 16))
    explicit = await s.writer.post(URL, json=hire_payload(s, manual_number))
    assert explicit.status_code == 201 and explicit.json()['employee_no'] == manual_number
    duplicate = await s.writer.post(URL, json=hire_payload(s, manual_number))
    assert duplicate.status_code == 404 and '已存在' in duplicate.json()['message']
    results = await asyncio.gather(s.writer.post(URL,json=hire_payload(s)), s.writer.post(URL,json=hire_payload(s)))
    assert all(item.status_code == 201 for item in results), [item.text for item in results]
    assert {item.json()['employee_no'] for item in results} == {f'E{original_next:04d}',f'E{original_next+1:04d}'}
    assert set(await actual(s)) == {(manual_number,'hire'), (f'E{original_next:04d}','hire'), (f'E{original_next+1:04d}','hire')}
    info = await s.a.get(f'{URL}/{explicit.json()["id"]}')
    assert info.status_code == 200 and info.json()['employee_no'] == manual_number


@pytest.mark.asyncio
async def test_manual_number_and_automatic_allocation_share_the_same_unique_space(hire_numbers):
    s = hire_numbers
    next_value = await next_sequence(s)
    code = f'E{next_value:04d}'
    wanted, automatic = await asyncio.gather(s.writer.post(URL,json=hire_payload(s,code)),
                                               s.writer.post(URL,json=hire_payload(s)))
    assert automatic.status_code == 201, automatic.text
    if wanted.status_code == 201:
        assert wanted.json()['employee_no'] == code
        assert automatic.json()['employee_no'] == f'E{next_value+1:04d}'
        expected = {(code,'hire'),(f'E{next_value+1:04d}','hire')}
    else:
        assert wanted.status_code == 404 and '已存在' in wanted.json()['message']
        assert automatic.json()['employee_no'] == code
        expected = {(code,'hire')}
    assert set(await actual(s)) == expected


@pytest.mark.asyncio
async def test_exhausted_auto_range_explains_manual_fallback(hire_numbers):
    s = hire_numbers
    supplied = await s.writer.post(URL,json=hire_payload(s,'E9999'))
    assert supplied.status_code == 201, supplied.text
    result = await s.writer.post(URL,json=hire_payload(s))
    assert result.status_code == 409 and result.json()['code'] == 'EMPLOYEE_NUMBER_EXHAUSTED'
    assert await actual(s) == [('E9999','hire')]
    manual_number = 'HI-' + uuid4().hex[:12]
    supplied = await s.writer.post(URL,json=hire_payload(s,manual_number))
    assert supplied.status_code == 201 and supplied.json()['employee_no'] == manual_number
