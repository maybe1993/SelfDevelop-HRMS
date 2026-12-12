"""真实经办查询和办理计件取价，另读版本、工资和权限结果。"""
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendancePeriod
from app.models.hr import LifecycleEvent
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from app.models.piecework import PieceworkPrice
from app.models.secondment import EmployeeSecondment
from app.models.system import Department, Employee
from app.services.piecework import PieceworkError, approved_basis
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import payroll_transactions, read_state  # noqa: F401
from tests.test_piecework import (
    PERMS, ROOT, approve, counts, line, payload, piecework_state, seed_reviewed_legacy_piecework,
    set_piecework_price, submit,
)

MANAGE = 'payroll:piecework_price_manage'
VISIBLE = {'payroll:view_amount': {'piecework': 'visible'}}


@pytest_asyncio.fixture
async def pricing(piecework_state):
    s = piecework_state
    s.project = '合成定价-' + uuid4().hex[:12]
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PieceworkPrice).where(PieceworkPrice.project == s.project))


def input_row(project, quantity='2', **values):
    return dict(project=project, quantity=quantity, unit='件', source='合成产量核对', **values)


async def quote(s, *, employee_id=None, department_id=None, period='2026-11', client=None, **params):
    return await (client or s.a).get(ROOT+'/quote', params=dict(
        employee_id=employee_id or s.eid, department_id=department_id or s.did,
        period=period, project=s.project, unit='件', **params,
    ))


async def detail(s, version, client=None):
    response = await (client or s.b).get(f'{ROOT}/versions/{version}')
    assert response.status_code == 200, response.text
    return response.json()


@asynccontextmanager
async def rehire_in_november(s, *, new_department_id=None):
    async with s.factory.begin() as db:
        employee = await db.get(Employee, s.eid)
        original = (employee.status, employee.hire_date, employee.leave_date,
                    employee.last_pay_date, employee.department_id)
        employee.status = 'probation'
        employee.hire_date = datetime(2026, 11, 20, tzinfo=timezone.utc)
        employee.leave_date = employee.last_pay_date = None
        employee.department_id = new_department_id if new_department_id is not None else s.did
        events = [
            LifecycleEvent(employee_id=s.eid, action='hire', status_after='probation',
                           effective_date=date(2026, 11, 1), department_after=s.did),
            LifecycleEvent(employee_id=s.eid, action='resign', status_before='probation', status_after='left',
                           effective_date=date(2026, 11, 15), last_pay_date=date(2026, 11, 25),
                           department_before=s.did, department_after=s.did),
            LifecycleEvent(employee_id=s.eid, action='rehire', status_before='left', status_after='probation',
                           effective_date=date(2026, 11, 20), department_before=s.did,
                           department_after=employee.department_id),
        ]
        db.add_all(events)
        await db.flush()
        event_ids = [event.id for event in events]
    try:
        yield
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.id.in_(event_ids)))
            employee = await db.get(Employee, s.eid)
            (employee.status, employee.hire_date, employee.leave_date,
             employee.last_pay_date, employee.department_id) = original


@pytest.mark.asyncio
async def test_price_priority_and_cross_month_versions(pricing):
    s = pricing
    company_nov = await set_piecework_price(s, '4', project=s.project)
    company_dec = await set_piecework_price(s, '9', project=s.project, period='2026-12')
    department = await set_piecework_price(s, '6', project=s.project, period='2026-10', department_id=s.did)
    personal = await set_piecework_price(s, '8', project=s.project, period='2026-12', employee_id=s.eid)
    for person, team, month, expected in [
        (s.eid, s.did, '2026-11', department), (s.eid, s.did, '2026-12', personal),
        (s.other_eid, s.other_did, '2026-11', company_nov),
        (s.other_eid, s.other_did, '2026-12', company_dec),
    ]:
        response = await quote(s, employee_id=person, department_id=team, period=month)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert (saved['price_id'], saved['scope'], saved['effective_period'], saved['unit_price']) == (
            expected['id'], expected['scope'], expected['effective_period'], expected['unit_price'],
        )
    first = await submit(s, payload(s, rows=[input_row(s.project, price_id=department['id'])]))
    december = payload(s, rows=[input_row(s.project, price_id=personal['id'])]) | {'period': '2026-12'}
    second = await submit(s, december)
    assert ((await detail(s, first))['amount'], (await detail(s, second))['amount']) == ('12.00', '16.00')


@pytest.mark.asyncio
async def test_cross_calendar_pay_period_quotes_actual_production_month(pricing):
    s = pricing
    november = await set_piecework_price(s, '5', project=s.project, department_id=s.did)
    december = await set_piecework_price(s, '8', project=s.project, period='2026-12', department_id=s.did)
    async with s.factory.begin() as db:
        payroll_period = AttendancePeriod(name=s.project, start_day=26, end_day=56, cross_month=True,
                                           scope_type='all', status='active')
        db.add(payroll_period)
        await db.flush()
        period_id = payroll_period.id
    try:
        assignment = await s.a.post('/api/v1/payroll/attendance-periods', json=dict(
            employee_ids=[s.eid], period_id=period_id, pay_month='2026-12',
            start_date='2026-11-26', end_date='2026-12-25',
        ))
        assert assignment.status_code == 200, assignment.text
        options = await s.a.get(ROOT+'/price-options', params={'employee_id': s.eid, 'period': '2026-12'})
        assert options.status_code == 200 and options.json()['production_months'] == ['2026-11', '2026-12']
        nov_quote = await quote(s, period='2026-12', production_month='2026-11')
        dec_quote = await quote(s, period='2026-12', production_month='2026-12')
        assert nov_quote.status_code == dec_quote.status_code == 200
        assert nov_quote.json()['price_id'] == november['id'] and dec_quote.json()['price_id'] == december['id']
        before = await counts(s)
        for missing_or_invalid in (input_row(s.project), input_row(s.project, production_month='2026-10')):
            rejected = await s.a.post(ROOT+'/batches', json=payload(s, rows=[missing_or_invalid]) | {'period': '2026-12'})
            assert rejected.status_code == 409 and await counts(s) == before
        rows = [input_row(s.project, '3', production_month='2026-11', price_id=november['id']),
                input_row(s.project, '1', production_month='2026-12', price_id=december['id'])]
        version = await submit(s, payload(s, rows=rows) | {'period': '2026-12'})
        assert (await approve(s, version)).status_code == 200
        current = await detail(s, version)
        assert current['period'] == '2026-12' and current['amount'] == '23.00'
        assert [(row['production_month'], row['price_period'], row['amount']) for row in current['lines']] == [
            ('2026-11', '2026-11', '15.00'), ('2026-12', '2026-12', '8.00'),
        ]
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollAttendancePeriod).where(PayrollAttendancePeriod.period_id == period_id))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == period_id))


@pytest.mark.asyncio
async def test_actual_transfer_and_secondment_need_separate_departments(pricing):
    s = pricing
    async with s.factory.begin() as db:
        borrowed = Department(code=s.project, name='计件合成借入部', level=1, status='active')
        db.add(borrowed)
        await db.flush()
        loan_dept = borrowed.id
        employee = await db.get(Employee, s.eid)
        employee.department_id = s.other_did
        db.add(LifecycleEvent(employee_id=s.eid, action='transfer', status_after='active',
            effective_date=date(2026, 11, 15), department_before=s.did, department_after=s.other_did))
        db.add(EmployeeSecondment(employee_id=s.eid, home_department_id=s.other_did, host_department_id=loan_dept,
            start_date=date(2026, 11, 20), end_date=date(2026, 11, 22), reason='合成生产借调', created_by=s.aid))
    try:
        nov = {'employee_id': s.eid, 'period': '2026-11'}
        options = await s.a.get(ROOT+'/price-options', params=nov)
        assert options.status_code == 200 and {item['id'] for item in options.json()['items']} == {
            s.did, s.other_did, loan_dept,
        }
        december = await s.a.get(ROOT+'/price-options', params=nov | {'period': '2026-12'})
        assert december.status_code == 200 and [item['id'] for item in december.json()['items']] == [s.other_did]
        for department_id, price in ((s.did, '3'), (s.other_did, '5'), (loan_dept, '7')):
            await set_piecework_price(s, price, project=s.project, department_id=department_id)
        before = await counts(s)
        without_department = await s.a.post(ROOT+'/batches', json=payload(s, rows=[input_row(s.project)]))
        assert without_department.status_code == 409 and await counts(s) == before
        split = [input_row(s.project, '2', department_id=team) for team in (s.did, s.other_did, loan_dept)]
        version = await submit(s, payload(s, rows=split))
        view = await detail(s, version)
        assert view['amount'] == '30.00'
        assert [(row['department_id'], row['unit_price'], row['amount']) for row in view['lines']] == [
            (s.did, '3.0000', '6.00'), (s.other_did, '5.0000', '10.00'), (loan_dept, '7.0000', '14.00'),
        ]
        assert (await patch_user(s.a, s.uid, {'employee_id': s.other_eid})).status_code == 200
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
        local = await role_login(s, PERMS, VISIBLE)
        limited = await local.get(ROOT+'/price-options', params=nov)
        assert limited.status_code == 200 and [item['id'] for item in limited.json()['items']] == [s.other_did]
        own_team = await quote(s, department_id=s.other_did, client=local)
        assert own_team.status_code == 200 and own_team.json()['unit_price'] == '5.0000'
        for hidden_team in (s.did, loan_dept):
            assert (await quote(s, department_id=hidden_team, client=local)).status_code == 404
        assert (await local.get(f'{ROOT}/versions/{version}')).status_code == 404
        assert (await approve(s, version, client=local)).status_code == 404
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PieceworkPrice).where(PieceworkPrice.department_id == loan_dept))
            await db.execute(delete(EmployeeSecondment).where(EmployeeSecondment.host_department_id == loan_dept))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid,
                                                         LifecycleEvent.action == 'transfer'))
            await db.execute(delete(Department).where(Department.id == loan_dept))


@pytest.mark.asyncio
@pytest.mark.parametrize('source_type', ['manual', 'import'])
async def test_same_department_rehire_requires_both_terms_and_new_review(pricing, source_type):
    s = pricing
    month = '2026-11'
    starts = ('2026-11-01', '2026-11-20')
    price = await set_piecework_price(s, '5', project=s.project, department_id=s.did)
    original_options = await s.a.get(ROOT+'/price-options', params={'employee_id': s.eid, 'period': month})
    assert original_options.status_code == 200, original_options.text
    assert 'work_terms' not in original_options.json()
    old_quote = await quote(s)
    assert old_quote.status_code == 200, old_quote.text
    assert 'work_term' not in old_quote.json()
    old_id = await submit(s, payload(s, rows=[input_row(s.project, '10', price_id=price['id'])]))
    assert (await approve(s, old_id)).status_code == 200
    old = await detail(s, old_id)
    assert old['amount'] == '50.00' and 'work_term' not in old['lines'][0]
    async with s.factory() as db:
        assert (await approved_basis(db, s.eid, month))['version_id'] == old_id

    async with rehire_in_november(s):
        options = await s.a.get(ROOT+'/price-options', params={'employee_id': s.eid, 'period': month})
        assert options.status_code == 200, options.text
        assert options.json()['production_months'] == [month]
        assert options.json()['work_terms'] == [
            dict(production_month=month, start=starts[0], end='2026-11-15', department_ids=[s.did]),
            dict(production_month=month, start=starts[1], end='2026-11-30', department_ids=[s.did]),
        ]
        for term in starts:
            priced = await quote(s, work_term=term)
            assert priced.status_code == 200, priced.text
            priced = priced.json()
            assert (priced['price_id'], priced['work_term']) == (price['id'], term)
        for invalid_quote in ({}, {'work_term': '2026-11-16'}):
            denied = await quote(s, **invalid_quote)
            assert denied.status_code == 409, denied.text
            assert denied.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'

        async with s.factory() as db:
            with pytest.raises(PieceworkError):
                await approved_basis(db, s.eid, month)
        assert await detail(s, old_id) == old
        before = await counts(s), await read_state(s)

        rows = [input_row(s.project, quantity, price_id=price['id'], work_term=term)
                for term, quantity in zip(starts, ('3', '7'), strict=True)]
        invalid_rows = [
            [input_row(s.project, '3', price_id=price['id']), rows[1]],
            [rows[0], rows[1] | {'work_term': '2026-11-16'}],
            [rows[0]],
        ]
        for invalid in invalid_rows:
            invalid_body = payload(s, rows=invalid) | {'source_type': source_type}
            invalid_body['entries'][0]['expected_version_id'] = old_id
            denied = await s.a.post(ROOT+'/batches', json=invalid_body)
            assert denied.status_code == 409, denied.text
            assert denied.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
        assert (await counts(s), await read_state(s)) == before
        assert await detail(s, old_id) == old

        body = payload(s, rows=rows) | {'source_type': source_type}
        new_id = await submit(s, body)
        pending = await detail(s, new_id)
        assert new_id != old_id and pending['sheet_id'] == old['sheet_id']
        assert (pending['source_type'], pending['status'], pending['amount']) == (source_type, 'pending', '50.00')
        assert [(row['work_term'], row['department_id'], row['price_id'], row['amount']) for row in pending['lines']] == [
            (starts[0], s.did, price['id'], '15.00'), (starts[1], s.did, price['id'], '35.00'),
        ]
        assert await detail(s, old_id) == old | {'is_latest': False}
        async with s.factory() as db:
            with pytest.raises(PieceworkError, match='尚未审核'):
                await approved_basis(db, s.eid, month)

        saved = await counts(s), await read_state(s)
        replay = await s.a.post(ROOT+'/batches', json=deepcopy(body))
        assert replay.status_code == 201, replay.text
        assert replay.json()['unchanged'] is True and replay.json()['version_ids'] == [new_id]
        changed = deepcopy(body)
        changed['entries'][0]['lines'][0]['work_term'] = starts[1]
        changed['entries'][0]['lines'][1]['work_term'] = starts[0]
        denied = await s.a.post(ROOT+'/batches', json=changed)
        assert denied.status_code == 409, denied.text
        assert denied.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
        assert (await counts(s), await read_state(s)) == saved
        assert await detail(s, new_id) == pending

        assert (await approve(s, new_id, client=s.a)).status_code == 409
        approved = await approve(s, new_id)
        assert approved.status_code == 200, approved.text
        reviewed = await detail(s, new_id)
        assert reviewed['status'] == 'approved' and reviewed['review']['actor_id'] == s.uid
        async with s.factory() as db:
            basis = await approved_basis(db, s.eid, month)
        assert (basis['version_id'], basis['amount'], basis['review']['id']) == (new_id, '50.00', reviewed['review']['id'])
        assert basis['parameters']['lines'] == pending['lines']
        assert await read_state(s) == before[1]
        assert await detail(s, old_id) == old | {'is_latest': False}


@pytest.mark.asyncio
async def test_rehire_terms_follow_production_month_and_attendance_window(pricing):
    s = pricing
    price = await set_piecework_price(s, '5', project=s.project, department_id=s.did)
    async with s.factory.begin() as db:
        period = AttendancePeriod(name=s.project, start_day=5, end_day=35, cross_month=True,
                                  scope_type='all', status='active')
        db.add(period)
        await db.flush()
        period_id = period.id
    try:
        assignment = await s.a.post('/api/v1/payroll/attendance-periods', json=dict(
            employee_ids=[s.eid], period_id=period_id, pay_month='2026-12',
            start_date='2026-11-05', end_date='2026-12-04',
        ))
        assert assignment.status_code == 200, assignment.text
        async with rehire_in_november(s):
            options = await s.a.get(ROOT+'/price-options', params={'employee_id': s.eid, 'period': '2026-12'})
            assert options.status_code == 200, options.text
            assert options.json()['production_months'] == ['2026-11', '2026-12']
            assert options.json()['work_terms'] == [
                dict(production_month='2026-11', start='2026-11-05', end='2026-11-15', department_ids=[s.did]),
                dict(production_month='2026-11', start='2026-11-20', end='2026-11-30', department_ids=[s.did]),
            ]
            december = await quote(s, period='2026-12', production_month='2026-12')
            assert december.status_code == 200, december.text
            assert 'work_term' not in december.json()
            rows = [
                input_row(s.project, '3', price_id=price['id'], production_month='2026-11', work_term='2026-11-05'),
                input_row(s.project, '0', price_id=price['id'], production_month='2026-11', work_term='2026-11-20'),
                input_row(s.project, '1', price_id=price['id'], production_month='2026-12'),
            ]
            version_id = await submit(s, payload(s, rows=rows) | {'period': '2026-12', 'source_type': 'import'})
            saved = await detail(s, version_id)
            assert saved['amount'] == '20.00'
            assert [(row['production_month'], row.get('work_term'), row['amount']) for row in saved['lines']] == [
                ('2026-11', '2026-11-05', '15.00'), ('2026-11', '2026-11-20', '0.00'), ('2026-12', None, '5.00'),
            ]
            assert 'work_term' not in saved['lines'][2]
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollAttendancePeriod).where(PayrollAttendancePeriod.period_id == period_id))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == period_id))


@pytest.mark.asyncio
async def test_rehire_import_infers_departments_from_each_work_term_within_scope(pricing):
    s = pricing
    month = '2026-11'
    old_price = await set_piecework_price(s, '4', project=s.project, department_id=s.did)
    new_price = await set_piecework_price(s, '7', project=s.project, department_id=s.other_did)
    first, second = '2026-11-01', '2026-11-20'
    rows = [input_row(s.project, '3', work_term=first), input_row(s.project, '2', work_term=second)]
    params = {'employee_id': s.eid, 'period': month}

    async with rehire_in_november(s, new_department_id=s.other_did):
        options = await s.b.get(ROOT+'/price-options', params=params)
        assert options.status_code == 200, options.text
        assert [(term['start'], term['department_ids']) for term in options.json()['work_terms']] == [
            (first, [s.did]), (second, [s.other_did]),
        ]
        before = await counts(s), await read_state(s)
        wrong = payload(s, rows=[rows[0] | {'department_id': s.other_did}, rows[1]]) | {'source_type': 'import'}
        denied = await s.a.post(ROOT+'/batches', json=wrong)
        assert denied.status_code == 409, denied.text
        assert denied.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
        assert '实际工作部门' in denied.json()['message']

        assert (await patch_user(s.a, s.uid, {'employee_id': s.other_eid})).status_code == 200
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
        local = await role_login(s, PERMS, VISIBLE)
        limited = await local.get(ROOT+'/price-options', params=params)
        assert limited.status_code == 200, limited.text
        assert [(term['start'], term['department_ids']) for term in limited.json()['work_terms']] == [
            (second, [s.other_did]),
        ]
        out_of_scope = payload(s, rows=list(reversed(rows))) | {'source_type': 'import'}
        denied = await local.post(ROOT+'/batches', json=out_of_scope)
        assert denied.status_code == 409, denied.text
        assert denied.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
        assert '负责范围' in denied.json()['message']
        assert (await counts(s), await read_state(s)) == before
        no_versions = await s.b.get(ROOT+'/sheets', params=params)
        assert no_versions.status_code == 200, no_versions.text
        assert no_versions.json()['total'] == 0

        version = await submit(s, payload(s, rows=rows) | {'source_type': 'import'})
        saved = await detail(s, version)
        assert (saved['source_type'], saved['status'], saved['amount']) == ('import', 'pending', '26.00')
        assert [(line['work_term'], line['department_id'], line['price_id'], line['unit_price'], line['amount'])
                for line in saved['lines']] == [
            (first, s.did, old_price['id'], '4.0000', '12.00'),
            (second, s.other_did, new_price['id'], '7.0000', '14.00'),
        ]
        unreadable = await local.get(f'{ROOT}/versions/{version}')
        assert unreadable.status_code == 404, unreadable.text
        assert await detail(s, version) == saved
        assert await read_state(s) == before[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', ['no_rate', 'stale_rate', 'manual_override'])
async def test_invalid_import_row_refuses_entire_batch(pricing, bad):
    s = pricing
    rate = await set_piecework_price(s, '3.25', project=s.project)
    common = input_row(s.project, price_id=rate['id'])
    denied = {
        'no_rate': input_row(s.project+'-无报价', unit_price='3.25'),
        'stale_rate': input_row(s.project, price_id=rate['id']+1),
        'manual_override': input_row(s.project, unit_price='0.01'),
    }[bad]
    body = payload(s, rows=[common]) | {'source_type': 'import'}
    body['entries'].append(dict(employee_id=s.other_eid, lines=[denied]))
    before = await counts(s), await read_state(s)
    rejected = await s.a.post(ROOT+'/batches', json=body)
    assert rejected.status_code == 409 and rejected.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
    assert (await counts(s), await read_state(s)) == before
    body['entries'][1]['lines'] = [common]
    accepted = await s.a.post(ROOT+'/batches', json=body)
    assert accepted.status_code == 201 and len(accepted.json()['version_ids']) == 2
    assert [(await detail(s, version))['amount'] for version in accepted.json()['version_ids']] == ['6.50', '6.50']


@pytest.mark.asyncio
async def test_same_amount_different_price_source_requires_reread_and_preserves_replay(pricing):
    s = pricing
    original_price = await set_piecework_price(s, '5', project=s.project, department_id=s.did)
    body = payload(s, rows=[input_row(s.project, price_id=original_price['id'])])
    version = await submit(s, body)
    original = await detail(s, version)
    assert original['status'] == 'pending' and original['amount'] == '10.00'
    personal = await set_piecework_price(s, '5', project=s.project, employee_id=s.eid)
    assert personal['id'] != original_price['id']
    before = await counts(s), await read_state(s)
    own_review = await approve(s, version, client=s.a)
    assert own_review.status_code == 409 and '自己' in own_review.json()['message']
    stale = await approve(s, version)
    assert stale.status_code == 409 and '单价' in stale.json()['message']
    replay = await s.a.post(ROOT+'/batches', json=deepcopy(body))
    assert replay.status_code == 201 and replay.json()['unchanged'] is True
    assert replay.json()['version_ids'] == [version]
    assert (await counts(s), await read_state(s)) == before
    assert await detail(s, version) == original
    revised = await submit(s, payload(s, rows=[input_row(s.project, price_id=personal['id'])]))
    assert (await approve(s, revised)).status_code == 200
    future = await set_piecework_price(s, '9', project=s.project, employee_id=s.eid, expected_price_id=personal['id'])
    saved = await detail(s, revised)
    assert saved['amount'] == '10.00' and saved['lines'][0]['price_id'] == personal['id']
    assert saved['review']['actor_id'] == s.uid
    assert (await quote(s)).json()['price_id'] == future['id']
    assert (await detail(s, version))['lines'] == original['lines']


@pytest.mark.asyncio
async def test_amount_permission_and_price_setting_control(pricing):
    s = pricing
    private = await set_piecework_price(s, '3.125', project=s.project, department_id=s.did)
    await set_piecework_price(s, '9.875', project=s.project, department_id=s.other_did)
    await set_piecework_price(s, '11', project=s.project)
    version = await submit(s, payload(s, rows=[input_row(s.project)]))
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    masked = await role_login(s, [*PERMS, MANAGE], {})
    assert (await quote(s, client=masked)).status_code == 403
    assert (await masked.get(ROOT+'/prices', params={'project': s.project})).status_code == 403
    hidden = await detail(s, version, masked)
    assert hidden['amount'] == '***' and set(hidden['lines'][0].values()) == {'***'}
    writer = await role_login(s, PERMS, VISIBLE)
    assert (await quote(s, client=writer)).json()['price_id'] == private['id']
    assert (await writer.get(ROOT+'/prices')).status_code == 403
    manager = await role_login(s, [MANAGE], VISIBLE)
    found = await manager.get(ROOT+'/prices', params={'project': s.project})
    assert found.status_code == 200 and [row['id'] for row in found.json()['items']] == [private['id']]
    saved = await set_piecework_price(s, '3.25', project=s.project, department_id=s.did,
                                      expected_price_id=private['id'], client=manager)
    async with s.factory() as db:
        previous = await db.get(PieceworkPrice, private['id'])
        assert str(previous.unit_price) == '3.1250' and previous.department_id == s.did and saved['id'] != previous.id


async def independent_price_history(s):
    response = await s.b.get(ROOT+'/prices', params={'project': s.project, 'unit': '件'})
    assert response.status_code == 200, response.text
    records = response.json()
    assert records['total'] == len(records['items'])
    return records['items']


@pytest.mark.asyncio
async def test_price_departments_requires_price_management_and_amount_visibility(pricing):
    s = pricing
    own_price = await set_piecework_price(s, '4', project=s.project, department_id=s.did)
    other_price = await set_piecework_price(s, '8', project=s.project, department_id=s.other_did)
    company_price = await set_piecework_price(s, '10', project=s.project)
    original = await independent_price_history(s)
    assert original == [company_price, other_price, own_price]
    endpoint = ROOT + '/price-departments'

    company_manager = await role_login(s, [MANAGE], VISIBLE)
    company_options = await company_manager.get(endpoint)
    assert company_options.status_code == 200
    assert company_options.json()['can_manage_company'] is True
    department_ids = {row['id'] for row in company_options.json()['items']}
    assert {s.did, s.other_did} <= department_ids

    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    department_manager = await role_login(s, [MANAGE], VISIBLE)
    department_options = await department_manager.get(endpoint)
    assert department_options.status_code == 200
    assert department_options.json() == {
        'items': [{'id': s.did, 'name': '计件甲部'}],
        'can_manage_company': False,
    }

    for permissions, visibility in (
        (['payroll:piecework_read'], VISIBLE),
        (['payroll:piecework_write'], VISIBLE),
        ([MANAGE], {'payroll:view_amount': {'payroll': 'visible'}}),
    ):
        reader = await role_login(s, permissions, visibility)
        assert (await reader.get(endpoint)).status_code == 403

    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
    independent = await role_login(s, [MANAGE], VISIBLE)
    assert independent.cookies.get('session_id')
    assert independent.cookies.get('session_id') != company_manager.cookies.get('session_id')
    readback = await independent.get(ROOT + '/prices', params={'project': s.project, 'unit': '件'})
    assert readback.status_code == 200
    assert readback.json() == {'items': original, 'total': len(original)}


@pytest.mark.asyncio
async def test_department_price_manager_cannot_save_other_department_employee_or_company_price(pricing):
    s = pricing
    foreign_department = await set_piecework_price(s, '8', project=s.project, department_id=s.other_did)
    foreign_employee = await set_piecework_price(s, '9', project=s.project, employee_id=s.other_eid)
    company = await set_piecework_price(s, '10', project=s.project)
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    manager = await role_login(s, [MANAGE], VISIBLE)
    allowed = await set_piecework_price(s, '4', project=s.project, employee_id=s.eid, client=manager)
    before = await independent_price_history(s)
    assert before == [allowed, company, foreign_employee, foreign_department]
    for target, scope in (
        (foreign_department, {'department_id': s.other_did}),
        (foreign_employee, {'employee_id': s.other_eid}),
        (company, {}),
    ):
        body = dict(project=s.project, unit='件', effective_period='2026-11', unit_price='12',
                    reason='合成部门范围检查', expected_price_id=target['id'], **scope)
        denied = await manager.post(ROOT+'/prices', json=body)
        assert denied.status_code == 404 and denied.json()['code'] == 'NOT_FOUND'
        assert await independent_price_history(s) == before


@pytest.mark.asyncio
async def test_same_month_price_correction_can_only_use_expected_price_id_once(pricing):
    s = pricing
    original = await set_piecework_price(s, '4', project=s.project, department_id=s.did)
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    manager = await role_login(s, [MANAGE], VISIBLE)
    body = dict(project=s.project, unit='件', department_id=s.did, effective_period='2026-11',
                unit_price='5.25', reason='合成同月定价更正', expected_price_id=original['id'])
    first = await manager.post(ROOT+'/prices', json=body)
    assert first.status_code == 201, first.text
    updated = first.json()
    assert updated['id'] != original['id'] and updated['unit_price'] == '5.2500'
    assert await independent_price_history(s) == [updated, original]

    duplicate = await manager.post(ROOT+'/prices', json=body)
    stale_edit = await manager.post(ROOT+'/prices', json=body | {'unit_price': '7.00'})
    for response in (duplicate, stale_edit):
        assert response.status_code == 409 and response.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
        assert '刷新' in response.json()['message']
    assert await independent_price_history(s) == [updated, original]
    active = await quote(s, client=s.b)
    assert active.status_code == 200 and active.json()['price_id'] == updated['id']


@pytest.mark.asyncio
async def test_legacy_reviewed_amount_remains_readable_without_any_price(pricing):
    s = pricing
    old_id = await seed_reviewed_legacy_piecework(s, '2026-11', [line('3', '5', s.project)])
    old = await detail(s, old_id)
    assert old['amount'] == '15.00' and old['status'] == 'approved' and 'price_id' not in old['lines'][0]
    async with s.factory() as db:
        assert await db.scalar(select(PieceworkPrice.id).where(PieceworkPrice.project == s.project)) is None
    new = payload(s, rows=[line('3', '5', s.project)]) | {'source_type': 'import'}
    new['entries'][0]['expected_version_id'] = old_id
    before = await counts(s), await read_state(s)
    rejected = await s.a.post(ROOT+'/batches', json=new)
    assert rejected.status_code == 409 and '没有适用的计件单价' in rejected.json()['message']
    assert (await counts(s), await read_state(s)) == before and await detail(s, old_id) == old
