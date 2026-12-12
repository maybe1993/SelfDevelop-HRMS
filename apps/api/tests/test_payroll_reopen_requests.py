"""用独立登录核对按人登记、重提和取消，不动原锁定工资。"""

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.system import Employee
from app.services.payroll_month_start import record_payroll_month_starts
from tests.rbac_client import patch_role
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_bank_exports import form, history, path
from tests.test_payroll_reopen_revision import (
    accounts, bank, contract_directory_reads, original_batch, original_rows,
)


VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}
GRANTS = ['payroll:read', 'payroll:reopen']


async def read_reopen_state(sample, acting_client, base, selection):
    reader, logged = await sample.login(is_admin=True)
    assert logged.status_code == 200, logged.text
    assert reader.cookies['session_id'] != acting_client.cookies['session_id']
    preview = await reader.post(base + '/preview', json=selection)
    assert preview.status_code == 200, preview.text
    wages = await reader.get(base.removesuffix('/reopen') + '/details')
    assert wages.status_code == 200, wages.text
    return reader, (preview.json(), wages.json())


async def _protected_amounts(sample, detail_id):
    async with sample.factory() as db:
        tax = await db.execute(select(TaxLedger.__table__).where(
            TaxLedger.employee_id.in_(sample.cd_people)).order_by(TaxLedger.id))
        items = await db.execute(select(PayrollDetailItem.__table__).where(
            PayrollDetailItem.detail_id == detail_id).order_by(PayrollDetailItem.id))
        return tax.all(), items.all()


@pytest.mark.asyncio
async def test_regular_department_role_reopens_only_own_staff_and_can_cancel_and_submit_again(original_batch):
    sample = original_batch
    own, outside = sample.cd_people
    base = f'/api/v1/payroll/tasks/{sample.task_id}/reopen'
    selection = {'employee_ids': [own, outside]}
    request = {'employee_id': own, 'request_key': 'my-reopen', 'reason': '核对原工资'}
    async with sample.factory.begin() as db:
        detail_id = await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == sample.task_id, PayrollDetail.employee_id == own))
        db.add(PayrollDetailItem(detail_id=detail_id, item_code='BASE', item_name='基本工资',
                                 amount=Decimal('530'), item_type='income'))
        db.add(TaxLedger(employee_id=own, tax_year=2026, cumulative_income=Decimal('530'),
                         cumulative_tax_paid=Decimal('16.75'), months_paid=11))
        employee = await db.get(Employee, own)
        expected_employee = dict(employee_id=own, detail_id=detail_id,
                                 employee_name=employee.name, employee_no=employee.employee_no)
    for employee, account in zip((own, outside), ('000000046503300', '000000046504400'), strict=True):
        assert (await sample.a.put(path(employee), json=form(account))).status_code == 200
    exported = await sample.a.post(history(sample))
    assert exported.status_code == 200
    assert (await sample.a.post(f'/api/v1/payroll/details/{detail_id}/payslip')).status_code == 201
    portal = await role_login(sample, ['portal:access'], {})
    payslip = f'/api/v1/payroll/my/payslips/{detail_id}'
    assert (await portal.post(payslip + '/acknowledge')).status_code == 200
    original_payslip = await portal.get(payslip)
    assert original_payslip.status_code == 200 and original_payslip.json()['acknowledged'] is True

    assert (await patch_role(sample.a, sample.rid, {'data_scope_type': 'dept'})).status_code == 200
    no_reopen = await role_login(sample, ['payroll:read'], VISIBLE)
    assert (await no_reopen.get(base + '/employees')).status_code == 403
    assert (await no_reopen.post(base + '/preview', json=selection)).status_code == 403
    assert (await no_reopen.post(base + '/revisions', json=request)).status_code == 403
    masked = await role_login(sample, GRANTS, {})
    assert (await masked.get(base + '/employees')).status_code == 403
    assert (await masked.post(base + '/preview', json=selection)).status_code == 403
    assert (await masked.post(base + '/revisions', json=request)).status_code == 403

    accounts_before = await original_rows(sample)
    amounts_before = await _protected_amounts(sample, detail_id)
    clerk = await role_login(sample, GRANTS, VISIBLE)
    identity = (await clerk.get('/api/v1/auth/me')).json()
    assert identity['is_super'] is False and set(identity['permissions']) == set(GRANTS)
    tasks = await clerk.get('/api/v1/payroll/tasks', params={'period': '2026-11'})
    assert tasks.status_code == 200
    task = next(row for row in tasks.json() if row['id'] == sample.task_id)
    assert task['whole_task_visible'] is False and task['employee_count'] == 1
    assert (await clerk.get(f'/api/v1/payroll/tasks/{sample.task_id}/details')).status_code == 404
    listed = await clerk.get(base + '/employees', params={'page': 1, 'page_size': 1})
    assert listed.status_code == 200 and listed.json() == {
        'items': [expected_employee], 'total': 1, 'page': 1, 'page_size': 1,
    }
    empty = await clerk.get(base + '/employees', params={'page': 2, 'page_size': 1})
    assert empty.status_code == 200 and empty.json() == {'items': [], 'total': 1, 'page': 2, 'page_size': 1}
    selected = await clerk.post(base + '/preview', json=selection)
    assert selected.status_code == 200
    [employee] = selected.json()['items']
    assert employee['employee_id'] == own and employee['status'] == 'eligible' and employee['can_register']
    _, before_outside_registration = await read_reopen_state(sample, clerk, base, selection)
    denied = await clerk.post(base + '/revisions', json=request | {'employee_id': outside})
    assert denied.status_code == 404
    _, after_outside_registration = await read_reopen_state(sample, clerk, base, selection)
    assert after_outside_registration == before_outside_registration

    response = await clerk.post(base + '/revisions', json=request)
    assert response.status_code == 201, response.text
    first = response.json()
    assert first['status'] == 'pending_review' and first['original_detail_id'] == employee['detail_id']
    assert first['tax_check']['status'] == 'manual_review'
    replay = await clerk.post(base + '/revisions', json=request)
    assert replay.status_code == 201 and replay.json() == first
    conflict = await clerk.post(base + '/revisions', json=request | {'request_key': 'another-request'})
    assert conflict.status_code == 409 and conflict.json()['code'] == 'PAYROLL_REOPEN_ALREADY_REGISTERED'
    assert len((await clerk.post(base + '/preview', json=selection)).json()['items'][0]['revisions']) == 1

    cancel_url = f'{base}/revisions/{first["id"]}/cancel'
    cancellation = {'employee_id': own, 'reason': '原工资已核对无误'}
    outside_revision = await sample.a.post(base + '/revisions', json={
        **request, 'employee_id': outside, 'request_key': 'other-department-reopen',
    })
    assert outside_revision.status_code == 201, outside_revision.text
    outside_cancel = f'{base}/revisions/{outside_revision.json()["id"]}/cancel'
    _, before_outside_cancel = await read_reopen_state(sample, clerk, base, selection)
    for url in (cancel_url, outside_cancel):
        denied = await clerk.post(url, json=cancellation | {'employee_id': outside})
        assert denied.status_code == 404, denied.text
        _, after_outside_cancel = await read_reopen_state(sample, clerk, base, selection)
        assert after_outside_cancel == before_outside_cancel

    cancelled = await clerk.post(cancel_url, json=cancellation)
    assert cancelled.status_code == 200, cancelled.text
    record = cancelled.json()
    assert record['status'] == 'cancelled' and record['cancel_reason'] == cancellation['reason']
    assert record['cancelled_at'] and record['cancelled_by'] == identity['username']
    assert (await clerk.post(cancel_url, json=cancellation)).json() == record
    assert (await clerk.post(cancel_url, json=cancellation | {'reason': '试图改旧原因'})).status_code == 409
    assert (await clerk.post(base + '/revisions', json=request)).json()['status'] == 'cancelled'

    new_login, result = await sample.login()
    assert result.status_code == 200 and new_login.cookies['session_id'] != clerk.cookies['session_id']
    [readback] = (await new_login.post(base + '/preview', json=selection)).json()['items']
    assert readback['can_register'] and readback['revisions'] == [record]
    replacement = await new_login.post(base + '/revisions', json=request | {'request_key': 'fresh-reopen'})
    assert replacement.status_code == 201 and replacement.json()['id'] != first['id']
    [current] = (await new_login.post(base + '/preview', json=selection)).json()['items']
    assert not current['can_register'] and [r['status'] for r in current['revisions']] == ['pending_review', 'cancelled']
    assert await original_rows(sample) == accounts_before
    assert await _protected_amounts(sample, detail_id) == amounts_before
    assert all(len(rows) == 1 for rows in amounts_before) and len(accounts_before[-1]) == 2
    employee_readback = await role_login(sample, ['portal:access'], {})
    assert employee_readback.cookies['session_id'] != portal.cookies['session_id']
    unchanged_payslip = await employee_readback.get(payslip)
    assert unchanged_payslip.status_code == 200 and unchanged_payslip.json() == original_payslip.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('missing_permission', ['payroll:reopen', 'payroll:read', 'payroll:view_amount'])
async def test_reopen_registration_and_cancel_keep_original_state_after_permission_change(
    original_batch, missing_permission,
):
    sample = original_batch
    own, colleague = sample.cd_people
    base = f'/api/v1/payroll/tasks/{sample.task_id}/reopen'
    selection = {'employee_ids': [own, colleague]}
    clerk = await role_login(sample, GRANTS, VISIBLE)
    registered = await clerk.post(base + '/revisions', json={
        'employee_id': own, 'request_key': 'pending-before-permission-change', 'reason': '核对原工资',
    })
    assert registered.status_code == 201, registered.text
    revision = registered.json()
    assert revision['status'] == 'pending_review'
    _, before = await read_reopen_state(sample, clerk, base, selection)
    targets = {row['employee_id']: row for row in before[0]['items']}
    assert targets[own]['revisions'][0]['id'] == revision['id']
    assert targets[colleague]['revisions'] == [] and targets[colleague]['can_register']
    original = await original_rows(sample)

    restricted = await role_login(sample, [code for code in GRANTS if code != missing_permission],
                                  {} if missing_permission == 'payroll:view_amount' else VISIBLE)
    requests = (
        (base + '/revisions', {
            'employee_id': colleague, 'request_key': 'denied-registration', 'reason': '继续核对另一名员工',
        }),
        (f'{base}/revisions/{revision["id"]}/cancel', {'employee_id': own, 'reason': '取消本次核对'}),
    )
    for client, status, permission in ((clerk, 401, None), (restricted, 403, missing_permission)):
        for url, payload in requests:
            denied = await client.post(url, json=payload)
            assert denied.status_code == status, denied.text
            assert denied.json().get('permission') == permission
            _, recovered = await read_reopen_state(sample, client, base, selection)
            assert recovered == before
    assert await original_rows(sample) == original


@pytest.mark.asyncio
async def test_batch_preview_distinguishes_each_eligible_person_and_keeps_original_statement(original_batch):
    sample = original_batch
    own, other = sample.cd_people
    base = f'/api/v1/payroll/tasks/{sample.task_id}/reopen'
    async with sample.factory.begin() as db:
        task = PayrollTask(period='2026-12', scheme_id=sample.scheme_id,
            status='calculated', idempotency_key=f'{sample.cd_prefix}-next')
        db.add(task)
        await db.flush()
        db.add(PayrollDetail(task_id=task.id, employee_id=other, period=task.period))
        await db.flush()
        await record_payroll_month_starts(db, task.id)
    response = await sample.a.post(base + '/preview', json={'employee_ids': [other, own]})
    assert response.status_code == 200
    assert {row['employee_id']: (row['status'], row['can_register']) for row in response.json()['items']} == {
        own: ('eligible', True), other: ('next_month_started', False),
    }
    for page, expected in enumerate(sorted((own, other)), start=1):
        listed = await sample.a.get(base + '/employees', params={'page': page, 'page_size': 1})
        assert listed.status_code == 200
        payload = listed.json()
        assert payload['total'] == 2 and payload['page'] == page
        assert [person['employee_id'] for person in payload['items']] == [expected]
    before = await original_rows(sample)
    request = {'employee_id': other, 'request_key': 'selected-person', 'reason': '核对工资'}
    refused = await sample.a.post(base + '/revisions', json=request)
    assert refused.status_code == 409 and refused.json()['code'] == 'PAYROLL_REOPEN_NEXT_MONTH_STARTED'
    accepted = await sample.a.post(base + '/revisions', json=request | {'employee_id': own})
    assert accepted.status_code == 201, accepted.text
    async with sample.factory() as db:
        values = await db.execute(select(PayrollDetail.employee_id, PayrollReopenRevision.id).select_from(PayrollDetail).join(
            PayrollReopenRevision, PayrollReopenRevision.original_detail_id == PayrollDetail.id,
        ).where(PayrollDetail.task_id == sample.task_id))
        assert values.all() == [(own, accepted.json()['id'])]
    assert await original_rows(sample) == before
