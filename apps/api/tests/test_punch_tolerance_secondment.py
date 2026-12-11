"""员工宽限的借调日期管辖及选人接口。"""
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete

from app.models.secondment import EmployeeSecondment
from tests.rbac_client import patch_role
from tests.test_attendance_punch_tolerance import (
    BASE,
    FIRST,
    LAST,
    PERMISSIONS,
    accounts,
    change,
    draft,
    login_role,
    remaining_settings_writer,
    rule_body,
    tolerance_settings,
)


LOAN_DAY = FIRST + timedelta(days=1)


@pytest_asyncio.fixture
async def loan_settings(tolerance_settings):
    s = tolerance_settings
    response = await s.admin.post('/api/v1/hr/secondments', json={
        'employee_id': s.rs_people[1], 'host_department_id': s.rs_departments[0],
        'start_date': str(LOAN_DAY), 'end_date': str(LOAN_DAY), 'reason': '独立核对借调期间考勤权限',
    })
    assert response.status_code == 201, response.text
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(EmployeeSecondment).where(EmployeeSecondment.id == response.json()['id']))


async def home_role(s):
    role = await patch_role(s.admin, s.rid, {
        'data_scope_type': 'dept_custom', 'department_ids': [s.rs_departments[1]], 'permission_codes': PERMISSIONS,
    })
    assert role.status_code == 200, role.text
    client, response = await s.login()
    assert response.status_code == 200 and client.cookies.get('session_id')
    return client


async def eligible(client, start, end):
    return await client.get(f'{BASE}/eligible-employees', params={'start_date': str(start), 'end_date': str(end)})


@pytest.mark.asyncio
async def test_only_attendance_department_for_all_dates_can_view_create_and_change_rule(loan_settings):
    s = loan_settings
    host_worker, borrower = s.rs_people
    crossing = await draft(s.admin, [borrower])
    regular = await draft(s.admin, [borrower], start=FIRST, end=FIRST)

    host = await login_role(s)
    borrowed = await draft(host, [host_worker, borrower], start=LOAN_DAY, end=LOAN_DAY)
    denied = await host.post(BASE, json=rule_body([borrower], start=LOAN_DAY))
    assert denied.status_code == 404
    response = await host.get(BASE)
    assert response.status_code == 200 and response.json() == [borrowed]
    assert (await change(host, crossing)).status_code == 404
    assert (await change(host, borrowed)).status_code == 200

    home = await home_role(s)
    response = await home.get(BASE)
    assert response.status_code == 200 and response.json() == [regular]
    assert (await home.post(BASE, json=rule_body([borrower], start=LOAN_DAY, end=LOAN_DAY))).status_code == 404
    assert (await change(home, borrowed, 'deactivate')).status_code == 404
    assert (await change(home, crossing)).status_code == 404
    assert (await change(home, regular)).status_code == 200

    host = await login_role(s)
    response = await change(host, borrowed, 'deactivate')
    assert response.status_code == 200 and response.json()['status'] == 'inactive'
    original = next(rule for rule in (await s.admin.get(BASE)).json() if rule['id'] == crossing['id'])
    assert original == crossing


@pytest.mark.asyncio
async def test_employee_candidates_check_middle_day_and_only_return_basic_identity(loan_settings):
    s = loan_settings
    host_worker, borrower = s.rs_people
    host = await login_role(s)
    one_day = await eligible(host, LOAN_DAY, LOAN_DAY)
    assert one_day.status_code == 200, one_day.text
    assert {row['id'] for row in one_day.json()} == {host_worker, borrower}
    assert all(set(row) == {'id', 'employee_no', 'name'} for row in one_day.json())
    whole = await eligible(host, FIRST, LAST)
    assert whole.status_code == 200 and {row['id'] for row in whole.json()} == {host_worker}
    assert (await eligible(host, LAST, FIRST)).status_code == 422
    assert (await eligible(host, FIRST, FIRST + timedelta(days=366))).status_code == 422

    home = await home_role(s)
    first_day = await eligible(home, FIRST, FIRST)
    last_day = await eligible(home, LAST, LAST)
    assert all(borrower in {row['id'] for row in response.json()} for response in (first_day, last_day))
    whole = await eligible(home, FIRST, LAST)
    assert whole.status_code == 200 and borrower not in {row['id'] for row in whole.json()}

    reader = await login_role(s, permissions=['attendance:read'])
    denied = await eligible(reader, LOAN_DAY, LOAN_DAY)
    assert denied.status_code == 403 and denied.json()['permission'] == 'attendance:write'
