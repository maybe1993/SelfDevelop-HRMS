"""通过真实登录核对普通薪资专员的病假工资权限，仅使用服务器隔离库。"""
from contextlib import asynccontextmanager
from decimal import Decimal
from secrets import token_hex
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.core.session import invalidate_sessions_for_users
from app.models.payroll import PayrollTask, TaxLedger
from app.models.system import Department, Employee, Role, User, UserRole
from tests.rbac_client import patch_role, patch_user
from tests.test_insurance_piecework_visibility import role_login
from tests.test_sick_leave_payroll_flow import (
    REVIEW_GRANTS, ROOT, VISIBLE, accounts, amounts, lock, payroll_transactions, read_statement,
    review_payload, save_review, sick_payroll, stored_state, trial,
)

READ = 'payroll:read'
CALCULATE = 'payroll:calculate'
LOCK = 'payroll:lock'


@pytest_asyncio.fixture
async def sick_payroll_departments(sick_payroll):
    sample = sick_payroll
    tag = 'SICK-ROLE-' + uuid4().hex[:12]
    async with sample.factory.begin() as db:
        own = Department(code=tag + '-A', name='病假工资隔离一部')
        other = Department(code=tag + '-B', name='病假工资隔离二部')
        db.add_all([own, other])
        await db.flush()
        departments = [own.id, other.id]
        employees = [Employee(employee_no=f'{tag}-{index}', name='病假工资权限演示员工',
                              department_id=department.id, status='active')
                     for index, department in enumerate((own, own, other))]
        db.add_all(employees)
        await db.flush()
        owner_id, verifier_id, outsider_id = people = [person.id for person in employees]
        target = await db.get(Employee, sample.eid)
        original_department = target.department_id
        target.department_id = own.id
    try:
        assert (await patch_user(sample.a, sample.uid, {'employee_id': owner_id})).status_code == 200
        assert (await patch_role(sample.a, sample.rid, {'data_scope_type': 'dept'})).status_code == 200
        yield sample, owner_id, verifier_id, outsider_id
    finally:
        assert (await patch_user(sample.a, sample.uid, {'clear_employee': True})).status_code == 200
        async with sample.factory.begin() as db:
            target = await db.get(Employee, sample.eid)
            target.department_id = original_department
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_(people)))
            await db.execute(delete(Department).where(Department.id.in_(departments)))


async def check_role(client, user_id, employee_id, permissions):
    reply = await client.get('/api/v1/auth/me')
    assert reply.status_code == 200, reply.text
    me = reply.json()
    assert me['user_id'] == user_id and me['employee_id'] == employee_id and not me['is_super']
    assert set(me['permissions']) == set(permissions)
    assert client.cookies.get('session_id')


@asynccontextmanager
async def another_department_account(sample, *, employee_id, permissions):
    username = 'sick_role_' + uuid4().hex
    password = token_hex(16)
    async with sample.factory.begin() as db:
        role = Role(code=username, name='病假工资隔离普通角色', data_scope_type='dept', status='active')
        user = User(username=username, password_hash=hash_password(password), employee_id=employee_id,
                    status='active', must_change_password=False)
        db.add_all([role, user])
        await db.flush()
        role_id, user_id = role.id, user.id
        db.add(UserRole(user_id=user_id, role_id=role_id))
    try:
        configured = await patch_role(sample.a, role_id, {'permission_codes': permissions, 'field_visibility': VISIBLE})
        assert configured.status_code == 200, configured.text

        async def new_login():
            client = sample.client()
            logged = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
            assert logged.status_code == 200, logged.text
            client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
            await check_role(client, user_id, employee_id, permissions)
            return client

        yield new_login
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(User).where(User.id == user_id))
            await db.execute(delete(Role).where(Role.id == role_id))
        await invalidate_sessions_for_users(sample.redis, [user_id])


@pytest.mark.asyncio
async def test_department_assessor_saves_and_outside_role_cannot_read_or_change_review(sick_payroll_departments):
    sample, owner_id, verifier_id, outsider_id = sick_payroll_departments
    detail_id = await trial(sample)
    specialist = await role_login(sample, REVIEW_GRANTS, VISIBLE)
    await check_role(specialist, sample.uid, owner_id, REVIEW_GRANTS)
    initial = await read_statement(specialist, detail_id)
    assert initial['employee_id'] == sample.eid and initial['employee_id'] != owner_id
    initial_amount = Decimal('10')
    accepted = await save_review(specialist, detail_id, review_payload(initial, str(initial_amount)))
    before = await stored_state(sample, detail_id)
    assert before['status'] == ('calculated', 'draft') and before['ledger'] is None
    assert [(row.id, row.version) for row in before['reviews']] == [(accepted['id'], 1)]
    path = f'{ROOT}/details/{detail_id}'
    batch_path = f'{ROOT}/tasks/{sample.tids[0]}/details'
    async with another_department_account(sample, employee_id=outsider_id, permissions=REVIEW_GRANTS) as login:
        outsider = await login()
        assert (await outsider.get(path)).status_code == 404
        assert (await outsider.get(batch_path)).status_code == 404
        denial = await outsider.post(path + '/sick-leave-review', json=review_payload(initial, '11', accepted['id']))
        assert denial.status_code == 404, denial.text

    async with another_department_account(sample, employee_id=verifier_id, permissions=[READ]) as login:
        viewer = await login()
        assert viewer.cookies['session_id'] != specialist.cookies['session_id']
        reread = await read_statement(viewer, detail_id)
        listing = await viewer.get(batch_path)
        assert listing.status_code == 200, listing.text
        visible, = listing.json()['items']
        assert visible['id'] == detail_id
        review = reread['sick_leave']['review']
        assert visible['sick_leave']['review'] == review
        assert review['id'] == accepted['id']
        assert Decimal(review['days'][0]['already_paid']) == initial_amount
        assert reread['sick_leave']['quote_ref'] == initial['sick_leave']['quote_ref']
        assert amounts(reread) == amounts(initial)
    assert await stored_state(sample, detail_id) == before


async def tax_months_paid(sample):
    async with sample.factory() as db:
        return await db.scalar(select(TaxLedger.months_paid).where(TaxLedger.employee_id == sample.eid,
                                                                  TaxLedger.tax_year == 2026))


@pytest.mark.asyncio
async def test_department_calculator_needs_separate_lock_grant_and_relogin_keeps_payroll_and_tax(sick_payroll_departments):
    sample, owner_id, verifier_id, _ = sick_payroll_departments
    grants = [*REVIEW_GRANTS, CALCULATE, LOCK]
    specialist = await role_login(sample, grants, VISIBLE)
    await check_role(specialist, sample.uid, owner_id, grants)
    detail_id = await trial(sample, specialist)
    initial = await read_statement(specialist, detail_id)
    accepted = await save_review(specialist, detail_id, review_payload(initial, '10'))

    async with another_department_account(sample, employee_id=verifier_id, permissions=[READ, CALCULATE]) as login:
        calculator = await login()
        assert await trial(sample, calculator) == detail_id
        calculated = await read_statement(calculator, detail_id)
        assert calculated['sick_leave']['status'] == 'applied'
        assert dict(amounts(calculated))['SICKPAY'] == Decimal('15')
        draft = await stored_state(sample, detail_id)
        assert draft['status'] == ('calculated', 'draft') and draft['ledger'] is None
        assert await tax_months_paid(sample) is None
        denied = await lock(sample, calculator)
        assert denied.status_code == 403, denied.text
        independent, logged = await sample.login()
        assert logged.status_code == 200 and independent.cookies['session_id'] != specialist.cookies['session_id']
        await check_role(independent, sample.uid, owner_id, grants)
        assert await read_statement(independent, detail_id) == calculated
        assert await stored_state(sample, detail_id) == draft
        assert await tax_months_paid(sample) is None

        finalized = await lock(sample, independent)
        assert finalized.status_code == 200, finalized.text
        locked = await stored_state(sample, detail_id)
        assert locked['status'] == ('locked', 'locked')
        assert locked['ledger'] == (1, Decimal(calculated['gross_pay']), Decimal(calculated['tax']))
        assert await tax_months_paid(sample) == 11
        async with sample.factory() as db:
            task = await db.get(PayrollTask, sample.tids[0])
            assert task.locked_by_user_id == sample.uid

        denied = await lock(sample, calculator)
        assert denied.status_code == 403, denied.text
        fresh_reader = await login()
        assert fresh_reader.cookies['session_id'] != calculator.cookies['session_id']
        readback = await read_statement(fresh_reader, detail_id)
        assert readback['status'] == 'locked' and readback['sick_leave']['review']['id'] == accepted['id']
        assert (readback['gross_pay'], readback['tax'], amounts(readback)) == (
            calculated['gross_pay'], calculated['tax'], amounts(calculated),
        )
        assert await stored_state(sample, detail_id) == locked
        assert await tax_months_paid(sample) == 11
