"""普通角色使用同一份重开病假核定表单。仅在服务器隔离库运行。"""

from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.system import Department, Employee
from tests.rbac_client import patch_role, patch_user
from tests.sick_reopen_fixture import (  # noqa: F401
    REOPEN_GRANTS, VISIBLE, accounts, payroll_transactions, sick_payroll, sick_reopen_case,
)
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import read_receipt, register, relock_storage
from tests.test_payroll_reopen_sick_leave import submission
from tests.test_sick_leave_payroll_role_scope import another_department_account, check_role


SAVE_KEY = 'department-sick-review-form'


@pytest_asyncio.fixture
async def department_reopen(sick_reopen_case):
    case = sick_reopen_case
    sample = case.sample
    prefix = f'SICK-REOPEN-{uuid4().hex[:12]}'
    async with sample.factory.begin() as db:
        own = Department(code=prefix + '-A', name='病假工资重开演示一部')
        outside = Department(code=prefix + '-B', name='病假工资重开演示二部')
        db.add_all([own, outside])
        await db.flush()
        departments = (own.id, outside.id)
        people = [Employee(employee_no=f'{prefix}-{index}', name='演示薪资专员',
                           department_id=department_id, status='active')
                  for index, department_id in enumerate(departments)]
        db.add_all(people)
        person = await db.get(Employee, sample.eid)
        earlier_department = person.department_id
        person.department_id = own.id
        await db.flush()
        owner_id, outside_id = (person.id for person in people)
    try:
        bind = await patch_user(sample.a, sample.uid, {'employee_id': owner_id})
        assert bind.status_code == 200, bind.text
        configured = await patch_role(sample.a, sample.rid, {'data_scope_type': 'dept'})
        assert configured.status_code == 200, configured.text
        yield case, owner_id, outside_id
    finally:
        cleared = await patch_user(sample.a, sample.uid, {'clear_employee': True})
        assert cleared.status_code == 200, cleared.text
        async with sample.factory.begin() as db:
            person = await db.get(Employee, sample.eid)
            person.department_id = earlier_department
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_((owner_id, outside_id))))
            await db.execute(delete(Department).where(Department.id.in_(departments)))


@asynccontextmanager
async def restricted_actor(sample, mode, owner_id, outside_id, missing):
    if mode == 'outside':
        async with another_department_account(sample, employee_id=outside_id, permissions=REOPEN_GRANTS) as login:
            yield await login()
        return

    if mode == 'self':
        updated = await patch_role(sample.a, sample.rid, {'data_scope_type': 'self'})
        assert updated.status_code == 200, updated.text
    permissions = [code for code in REOPEN_GRANTS if code != missing]
    visibility = {} if mode == 'hidden' else VISIBLE
    actor = await role_login(sample, permissions, visibility)
    await check_role(actor, sample.uid, owner_id, permissions)
    me = (await actor.get('/api/v1/auth/me')).json()
    assert me['data_scope_unrestricted'] is False
    assert me['field_visibility'] == visibility
    yield actor


async def stored(case, revision_id):
    sample = case.sample
    async with sample.factory() as db:
        drafts = (await db.execute(select(PayrollReopenTrial.__table__)
            .where(PayrollReopenTrial.revision_id == revision_id).order_by(PayrollReopenTrial.id))).all()
    return await case.stored_state(), await relock_storage(sample, case.original.task_id), drafts


async def read_back(observer, case, url):
    employee_id = case.sample.eid
    old = await observer.get(f'/api/v1/payroll/details/{case.original.id}')
    saved = await observer.get(url + '/saved', params={'employee_id': employee_id})
    pending = await observer.post(case.base + '/preview', json={'employee_ids': [employee_id]})
    for response in (old, saved, pending):
        assert response.status_code == 200, response.text
    return old.json(), saved.json(), pending.json()


@pytest.mark.asyncio
@pytest.mark.parametrize(('mode', 'missing', 'status'), [
    ('outside', None, 404),
    ('self', None, 404),
    ('hidden', 'payroll:view_amount', 403),
    ('permission', 'payroll:read', 403),
    ('permission', 'payroll:reopen', 403),
    ('permission', 'payroll:calculate', 403),
    ('permission', 'payroll:sick_leave_assess', 403),
], ids=['other-department', 'self-only', 'amount-hidden', 'no-read', 'no-reopen', 'no-calculate', 'no-assess'])
async def test_sick_reopen_form_requires_department_scope_and_each_grant(department_reopen, mode, missing, status):
    case, owner_id, outside_id = department_reopen
    sample = case.sample
    writer = await role_login(sample, REOPEN_GRANTS, VISIBLE)
    await check_role(writer, sample.uid, owner_id, REOPEN_GRANTS)
    assert owner_id != sample.eid
    assert (await writer.get('/api/v1/auth/me')).json()['data_scope_unrestricted'] is False
    revision = await register(writer, case.base, sample.eid, 'register-department-sick-review')
    url = case.trial_url(revision['id'])
    selected = {'employee_id': sample.eid}
    state_before = await stored(case, revision['id'])

    response = await writer.post(url + '/sick-leave', json=selected)
    assert response.status_code == 200, response.text
    result = response.json()
    assert {key: result[key] for key in ('employee_id', 'original_detail_id', 'revision_id', 'period')} == {
        'employee_id': sample.eid, 'original_detail_id': case.original.id,
        'revision_id': revision['id'], 'period': case.original.period,
    }
    quote = result['sick_leave']
    [day] = quote['days']
    assert quote['can_review'] and quote['status'] == 'pending' and quote['result'] is None
    assert (day['date'], day['sick_minutes'], day['scheduled_minutes']) == (
        str(case.original_source.day), 240, 480,
    )
    request = submission(case, quote)
    request['sick_leave_review']['days'][0]['already_paid'] = '20.00'
    preview = await writer.post(url, json=request)
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()['proposed']['gross_pay']) == Decimal('100005')
    assert await stored(case, revision['id']) == state_before

    save_request = {**request, 'request_key': SAVE_KEY, 'calculation_ref': preview.json()['calculation_ref']}
    saved = await writer.post(url + '/save', json=save_request)
    assert saved.status_code == 201, saved.text
    assert saved.json()['calculation_ref'] == save_request['calculation_ref']
    before = await stored(case, revision['id'])
    [draft] = before[2]
    assert (draft.id, draft.actor_user_id, draft.request_key) == (
        saved.json()['saved_trial']['id'], sample.uid, SAVE_KEY,
    )
    assert before[:2] == state_before[:2]
    before_reader, baseline_login = await sample.login(is_admin=True)
    assert baseline_login.status_code == 200, baseline_login.text
    expected = await read_back(before_reader, case, url)

    async with restricted_actor(sample, mode, owner_id, outside_id, missing) as actor:
        assert actor.cookies['session_id'] != writer.cookies['session_id']
        for endpoint, payload in ((url + '/sick-leave', selected), (url, request), (url + '/save', save_request)):
            denied = await actor.post(endpoint, json=payload)
            assert denied.status_code == status, denied.text
            error = denied.json()
            assert error['code'] == ('NOT_FOUND' if status == 404 else 'FORBIDDEN')
            if status == 403:
                assert error['permission'] == missing
            assert set(error) <= {'code', 'permission', 'message'}

            observer, logged = await sample.login(is_admin=True)
            assert logged.status_code == 200, logged.text
            assert observer.cookies['session_id'] not in (
                actor.cookies['session_id'], before_reader.cookies['session_id'],
            )
            old, draft_read, pending = await read_back(observer, case, url)
            assert (old, draft_read, pending) == expected
            assert old['sick_leave']['review']['id'] == case.initial_review['id']
            assert Decimal(old['tax']) == case.original.tax
            assert draft_read['saved_trial']['id'] == draft.id
            [target] = pending['items']
            assert target['detail_id'] == case.original.id and target['previous_locks'] == []
            assert target['can_register'] is False
            assert [(row['id'], row['status']) for row in target['revisions']] == [(revision['id'], 'pending_review')]
            assert await read_receipt(observer, url + '/lock', sample.eid) is None
            assert await stored(case, revision['id']) == before
