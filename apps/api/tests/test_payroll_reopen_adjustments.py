"""服务器隔离库核对工资重开逐笔处理原调整及新版实发。"""

from contextlib import asynccontextmanager
from copy import deepcopy
from decimal import Decimal
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.payroll import PayrollAdjustment, PayrollDetail, PayslipIssue
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.system import Employee
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import (  # noqa: F401
    TRIAL_GRANTS, VISIBLE, change_salary, lock_request, read_receipt, register, relock_case, relock_storage,
)
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401
from tests.test_sick_leave_payroll_role_scope import another_department_account


ROOT = '/api/v1/payroll'
GRANTS = [*TRIAL_GRANTS, 'payroll:lock', 'payroll:adjust']
OLD_ADJUSTMENT_TOTAL = Decimal('13.75')


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def adjust(client, detail_id, kind, amount, reason, last=0):
    result = ok(await client.post(f'{ROOT}/details/{detail_id}/adjustments', json={
        'adjust_type': kind, 'amount': amount, 'reason': reason, 'expected_last_adjustment_id': last,
    }), 201)
    assert result['detail_id'] == detail_id
    return dict(id=result['id'], adjust_type=kind, amount=Decimal(amount), reason=reason)


@pytest_asyncio.fixture
async def adjusted_relock(relock_case):
    sample, original, base = relock_case
    try:
        writer = await role_login(sample, GRANTS, VISIBLE)
        me = ok(await writer.get('/api/v1/auth/me'))
        assert me['user_id'] == sample.uid and not me['is_super'] and 'payroll:adjust' in me['permissions']
        addition = await adjust(writer, original.id, 'supplement', '15.00', '合成原单补发十五元')
        revision = await register(writer, base, sample.eid, 'open-adjusted-wage')
        url = f"{base}/revisions/{revision['id']}/trial"
        await change_salary(sample, '110000')
        first_review = ok(await writer.post(url, json={'employee_id': sample.eid}))['adjustment_review']
        assert re.fullmatch(r'[0-9a-f]{64}', first_review['reference'])
        assert [row['id'] for row in first_review['rows']] == [addition['id']]
        deduction = await adjust(writer, original.id, 'reversal', '-1.25',
                                 '合成原单扣回一元二角五分', addition['id'])
        yield SimpleNamespace(sample=sample, original=original, base=base, writer=writer, revision=revision, url=url,
            old_reference=first_review['reference'], additions=[addition, deduction])
    finally:
        async with sample.factory.begin() as db:
            detail_ids = select(PayrollDetail.id).where(PayrollDetail.task_id == original.task_id,
                                                        PayrollDetail.employee_id == sample.eid)
            await db.execute(delete(PayslipIssue).where(PayslipIssue.detail_id.in_(detail_ids)))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(
                detail_ids.where(PayrollDetail.id != original.id),
            )))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id == original.id))


async def adjustment_rows(case):
    async with case.sample.factory() as db:
        rows = await db.execute(select(PayrollAdjustment.__table__).join(PayrollDetail).where(
            PayrollDetail.employee_id == case.sample.eid, PayrollDetail.task_id == case.original.task_id,
        ).order_by(PayrollAdjustment.id))
        return rows.all()


async def snapshot(case):
    async with case.sample.factory() as db:
        trials = (await db.execute(select(PayrollReopenTrial.__table__).where(
            PayrollReopenTrial.revision_id == case.revision['id'],
        ).order_by(PayrollReopenTrial.id))).all()
    return (
        await protected_rows(case.sample), await relock_storage(case.sample, case.original.task_id),
        await adjustment_rows(case), trials,
    )


async def independent_admin(case, actor):
    observed, logged = await case.sample.login(is_admin=True)
    assert logged.status_code == 200, logged.text
    assert observed.cookies['session_id'] != actor.cookies['session_id']
    return observed


async def read_pending(case, client):
    sample = case.sample
    original = ok(await client.get(f'{ROOT}/details/{case.original.id}'))
    saved = ok(await client.get(case.url + '/saved', params={'employee_id': sample.eid}))
    [pending] = ok(await client.post(case.base + '/preview', json={'employee_ids': [sample.eid]}))['items']
    assert pending['detail_id'] == case.original.id and pending['previous_locks'] == []
    assert [(row['id'], row['status']) for row in pending['revisions']] == [(case.revision['id'], 'pending_review')]
    assert Decimal(original['final_net_pay']) == case.original.net_pay + OLD_ADJUSTMENT_TOTAL
    assert Decimal(original['net_pay']) == case.original.net_pay and Decimal(original['tax']) == case.original.tax
    assert await read_receipt(client, case.url + '/lock', sample.eid) is None
    return original, saved, pending


async def assert_unchanged_after_denial(case, actor, before, expected):
    reader = await independent_admin(case, actor)
    assert await read_pending(case, reader) == expected
    assert await snapshot(case) == before


def rows_with_amounts(rows, type_key):
    return [(row[type_key], Decimal(row['amount']), row['reason']) for row in rows]


async def initial_review(case):
    trial = ok(await case.writer.post(case.url, json={'employee_id': case.sample.eid}))
    review = trial['adjustment_review']
    assert re.fullmatch(r'[0-9a-f]{64}', review['reference'])
    assert review['reference'] != case.old_reference
    assert review['complete'] is False and review['proposed_final_net'] is None
    assert Decimal(review['original_final_net']) == case.original.net_pay + OLD_ADJUSTMENT_TOTAL
    assert [{**row, 'amount': Decimal(row['amount'])} for row in review['rows']] == [
        {**row, 'decision': None} for row in case.additions
    ]
    return trial


def choices(case, reference, decisions):
    return {'employee_id': case.sample.eid, 'adjustment_review': {
        'reference': reference, 'choices': [
            {'id': row['id'], 'decision': decision} for row, decision in zip(case.additions, decisions, strict=True)
        ],
    }}


async def save_trial(case, request, preview, key):
    return ok(await case.writer.post(case.url + '/save', json={
        **request, 'calculation_ref': preview['calculation_ref'], 'request_key': key,
    }), 201)


@pytest.mark.asyncio
@pytest.mark.parametrize('decisions', [('carry', 'included'), ('included', 'carry')],
                         ids=['carry-supplement', 'carry-reversal'])
async def test_relock_uses_saved_adjustment_choices_and_preserves_old_wages_tax_and_payslips(adjusted_relock, decisions):
    case = adjusted_relock
    sample, original = case.sample, case.original
    original_url = f'{ROOT}/details/{original.id}'
    employee_url = f'{ROOT}/my/payslips/{original.id}'
    ok(await sample.a.post(original_url + '/payslip'), 201)
    async with another_department_account(sample, employee_id=sample.eid, permissions=['portal:access']) as login:
        employee = await login()
        ok(await employee.post(employee_url + '/acknowledge'))
        old_payslip = ok(await employee.get(employee_url))
        assert old_payslip['acknowledged']
        assert rows_with_amounts(old_payslip['adjustments'], 'type') == [
            (row['adjust_type'], row['amount'], row['reason']) for row in case.additions
        ]
        assert Decimal(old_payslip['final_net_pay']) == original.net_pay + OLD_ADJUSTMENT_TOTAL

        unconfirmed = await initial_review(case)
        unfinished = await save_trial(case, {'employee_id': sample.eid}, unconfirmed, 'save-without-decisions')
        assert unfinished['adjustment_review']['complete'] is False
        expected = await read_pending(case, sample.b)
        before = await snapshot(case)
        lock_url = case.url + '/lock'
        denied = await case.writer.post(lock_url, json=lock_request(unfinished, 'unfinished-relock'))
        assert denied.status_code == 409, denied.text
        await assert_unchanged_after_denial(case, case.writer, before, expected)

        request = choices(case, unconfirmed['adjustment_review']['reference'], decisions)
        preview = ok(await case.writer.post(case.url, json=request))
        selected = preview['adjustment_review']
        assert selected['complete'] is True and [row['decision'] for row in selected['rows']] == list(decisions)
        [carry] = [row for row, decision in zip(case.additions, decisions, strict=True) if decision == 'carry']
        expected_net, expected_tax = original.net_pay + 9000, original.tax + 1000
        final_net = expected_net + carry['amount']
        delta = final_net - (original.net_pay + OLD_ADJUSTMENT_TOTAL)
        assert Decimal(selected['original_final_net']) == original.net_pay + OLD_ADJUSTMENT_TOTAL
        assert Decimal(selected['proposed_final_net']) == final_net
        assert Decimal(preview['original']['net_pay']) == original.net_pay
        assert Decimal(preview['proposed']['net_pay']) == expected_net
        assert Decimal(preview['proposed']['tax']) == expected_tax
        assert Decimal(preview['net_difference']) == delta
        confirmed = await save_trial(case, request, preview, 'save-complete-decisions')
        assert confirmed['adjustment_review'] == selected
        assert Decimal(confirmed['net_difference']) == delta
        before = await snapshot(case)

        payload = lock_request(confirmed, 'adjustments-relock-once')
        receipt = ok(await case.writer.post(lock_url, json=payload))
        assert receipt['status'] == 'locked' and receipt['original_detail_id'] == original.id
        assert Decimal(receipt['net_difference']) == delta
        replacement_id = receipt['replacement_detail_id']
        assert replacement_id != original.id
        reader = await independent_admin(case, case.writer)
        assert await read_receipt(reader, lock_url, sample.eid) == receipt
        assert ok(await reader.get(original_url)) == expected[0]
        new_url = f'{ROOT}/details/{replacement_id}'
        new = ok(await reader.get(new_url))
        assert (Decimal(new['net_pay']), Decimal(new['final_net_pay']), Decimal(new['tax'])) == (
            expected_net, final_net, expected_tax,
        )
        retained = [(carry['adjust_type'], carry['amount'], carry['reason'])]
        assert rows_with_amounts(new['adjustments'], 'type') == retained
        assert {row['id'] for row in new['adjustments']}.isdisjoint({row['id'] for row in case.additions})
        [current] = ok(await reader.get(f'{ROOT}/tasks/{original.task_id}/details'))['items']
        assert current['id'] == replacement_id and Decimal(current['final_net_pay']) == final_net
        task, = [row for row in ok(await reader.get(f'{ROOT}/tasks', params={'period': original.period}))
                 if row['id'] == original.task_id]
        assert task['employee_count'] == 1
        assert (Decimal(task['total_net']), Decimal(task['total_tax'])) == (final_net, expected_tax)

        after = await snapshot(case)
        old_payroll, old_storage, old_adjustments, old_trials = before
        payroll, storage, adjustments, trials = after
        assert payroll[0] == old_payroll[0]
        assert [row for row in payroll[1] if row.id != replacement_id] == old_payroll[1]
        assert [row for row in payroll[2] if row.detail_id != replacement_id] == old_payroll[2]
        assert [row for row in adjustments if row.detail_id != replacement_id] == old_adjustments
        [carried] = [row for row in adjustments if row.detail_id == replacement_id]
        assert (carried.adjust_type, carried.amount, carried.reason) == retained[0]
        [ledger_before], [ledger_after] = old_payroll[3], payroll[3]
        assert ledger_after.version == ledger_before.version + 1 and ledger_after.months_paid == ledger_before.months_paid
        assert ledger_after.cumulative_income - ledger_before.cumulative_income == 10000
        assert ledger_after.cumulative_tax_paid - ledger_before.cumulative_tax_paid == 1000
        assert storage['payslips'] == old_storage['payslips']
        assert storage['generations'][:-1] == old_storage['generations'] and trials == old_trials
        assert ok(await case.writer.post(lock_url, json=payload)) == receipt
        assert await snapshot(case) == after

        employee_reader = await login()
        assert employee_reader.cookies['session_id'] != employee.cookies['session_id']
        assert ok(await employee_reader.get(employee_url)) == old_payslip
        new_payslip_url = f'{ROOT}/my/payslips/{replacement_id}'
        assert (await employee_reader.get(new_payslip_url)).status_code == 404
        ok(await sample.a.post(new_url + '/payslip'), 201)
        new_payslip = ok(await employee_reader.get(new_payslip_url))
        assert rows_with_amounts(new_payslip['adjustments'], 'type') == retained
        assert (Decimal(new_payslip['net_pay']), Decimal(new_payslip['final_net_pay']), Decimal(new_payslip['tax'])) == (
            expected_net, final_net, expected_tax,
        )
        assert not new_payslip['acknowledged']
        payslips = {row['detail_id']: row for row in ok(await employee_reader.get(f'{ROOT}/my/payslips'))}
        assert set(payslips) == {original.id, replacement_id}
        assert Decimal(payslips[original.id]['final_net_pay']) == original.net_pay + OLD_ADJUSTMENT_TOTAL
        assert Decimal(payslips[replacement_id]['final_net_pay']) == final_net


@asynccontextmanager
async def other_wage_adjustment(case):
    sample = case.sample
    async with sample.factory.begin() as db:
        other = Employee(employee_no=f'PT-OTHER-{uuid4().hex[:12]}', name='调整串单演示员工', status='active')
        db.add(other)
        await db.flush()
        draft = PayrollDetail(task_id=case.original.task_id, employee_id=other.id, period=case.original.period,
            gross_pay=Decimal(800), taxable_income=Decimal(800), tax=Decimal(0), net_pay=Decimal(800), status='locked')
        db.add(draft)
        await db.flush()
        employee_id, detail_id = other.id, draft.id
    try:
        stored = await adjust(sample.a, detail_id, 'supplement', '2.00', '另一名演示员工单独补发两元')
        yield stored['id']
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id == detail_id))
            await db.execute(delete(PayrollDetail).where(PayrollDetail.id == detail_id))
            await db.execute(delete(Employee).where(Employee.id == employee_id))


@pytest.mark.asyncio
async def test_bad_or_unauthorized_adjustment_choices_do_not_change_existing_draft(adjusted_relock):
    case = adjusted_relock
    sample = case.sample
    preview = await initial_review(case)
    request = choices(case, preview['adjustment_review']['reference'], ('carry', 'included'))
    selected = ok(await case.writer.post(case.url, json=request))
    existing = await save_trial(case, request, selected, 'existing-reviewed-adjustment-draft')
    expected = await read_pending(case, sample.b)
    before = await snapshot(case)
    correct = request['adjustment_review']['choices']
    async with other_wage_adjustment(case) as other_id:
        for mode, changes in (
            ('missing', {'choices': correct[:1]}),
            ('duplicate', {'choices': [*correct, correct[0]]}),
            ('foreign', {'choices': [correct[0], {**correct[1], 'id': other_id}]}),
            ('stale', {'reference': case.old_reference}),
        ):
            invalid = deepcopy(request)
            invalid['adjustment_review'].update(changes)
            for url, body in (
                (case.url, invalid),
                (case.url + '/save', {**invalid, 'request_key': 'invalid-' + mode,
                                     'calculation_ref': existing['calculation_ref']}),
            ):
                refused = await case.writer.post(url, json=body)
                assert refused.status_code == 409, refused.text
                await assert_unchanged_after_denial(case, case.writer, before, expected)

    limited = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    me = ok(await limited.get('/api/v1/auth/me'))
    assert me['is_super'] is False and 'payroll:adjust' not in me['permissions']
    hidden = ok(await limited.post(case.url, json={'employee_id': sample.eid}))
    assert hidden['adjustment_review']['rows'] == []
    for url, body in (
        (case.url, request),
        (case.url + '/save', {**request, 'request_key': 'existing-reviewed-adjustment-draft',
                             'calculation_ref': existing['calculation_ref']}),
    ):
        denied = await limited.post(url, json=body)
        assert denied.status_code == 403, denied.text
        assert denied.json()['permission'] == 'payroll:adjust'
        await assert_unchanged_after_denial(case, limited, before, expected)


@pytest.mark.asyncio
async def test_reopen_without_original_adjustments_omits_review(relock_case):
    sample, original, base = relock_case
    writer = await role_login(sample, GRANTS, VISIBLE)
    revision = await register(writer, base, sample.eid, 'reopen-no-original-adjustments')
    response = await writer.post(f"{base}/revisions/{revision['id']}/trial", json={'employee_id': sample.eid})
    trial = ok(response)
    assert trial['original_detail_id'] == original.id and 'adjustment_review' not in trial


@pytest.mark.asyncio
@pytest.mark.parametrize('decisions', [('carry', 'included'), ('included', 'carry')],
                         ids=['carry-supplement', 'carry-reversal'])
async def test_exported_adjusted_wage_relocks_without_reissuing_the_bank_batch(relock_case, monkeypatch, decisions):
    from secrets import token_urlsafe

    from pydantic import SecretStr

    from app.core.config import get_settings
    from app.models.payroll_bank import PayrollBankAccount, PayrollBankExport, PayrollBankExportLine
    from tests.test_payroll_bank_exports import EXPORT, FULL, MANAGE, form, path, workbook

    sample, original, base = relock_case
    monkeypatch.setattr(get_settings(), 'PAYROLL_BANK_KEY', SecretStr(token_urlsafe(48)))
    grants = [*GRANTS, EXPORT, MANAGE]
    original_url = f'{ROOT}/details/{original.id}'
    exports_url = f'{ROOT}/tasks/{original.task_id}/bank-exports'
    old_number, current_number = '000000046501100', '000000046502200'
    export_ids = select(PayrollBankExport.id).where(PayrollBankExport.task_id == original.task_id)
    export_query = select(PayrollBankExport.__table__).where(PayrollBankExport.id.in_(export_ids))
    line_query = select(PayrollBankExportLine.__table__).where(PayrollBankExportLine.export_id.in_(export_ids))

    try:
        clerk = await role_login(sample, grants, FULL)
        identity = ok(await clerk.get('/api/v1/auth/me'))
        assert not identity['is_super'] and identity['user_id'] == sample.uid
        assert set(identity['permissions']) == set(grants)

        supplement = await adjust(clerk, original.id, 'supplement', '15.00', '合成旧工资补发十五元')
        reversal = await adjust(clerk, original.id, 'reversal', '-1.25', '合成旧工资扣回一元二角五分', supplement['id'])
        additions = [supplement, reversal]
        old_account = ok(await clerk.put(path(sample.eid), json=form(old_number)))['account']
        old_final = original.net_pay + OLD_ADJUSTMENT_TOTAL
        old_wage = ok(await clerk.get(original_url))
        assert Decimal(old_wage['net_pay']) == original.net_pay
        assert Decimal(old_wage['final_net_pay']) == old_final

        [file_row] = workbook(await clerk.post(exports_url))
        async with sample.factory() as db:
            employee_no = (await db.get(Employee, sample.eid)).employee_no
            [old_export] = (await db.execute(export_query)).all()
            [old_line] = (await db.execute(line_query)).all()
        assert (file_row[0], file_row[1], Decimal(str(file_row[2]))) == (employee_no, old_number, old_final)
        assert old_export.created_by == sample.uid
        assert (old_line.detail_id, old_line.account_version_id, old_line.net_pay) == (
            original.id, old_account['version_id'], old_final,
        )
        old_history = ok(await clerk.get(exports_url))
        [history_record] = old_history['items']
        assert (history_record['id'], history_record['people'], Decimal(history_record['total_amount'])) == (
            old_export.id, 1, old_final,
        )
        lines_url = f'{exports_url}/{old_export.id}/lines'
        lines_reply = await clerk.get(lines_url)
        old_lines = ok(lines_reply)
        [historical_line] = old_lines['items']
        assert historical_line['detail_id'] == original.id and historical_line['last_four'] == old_number[-4:]
        assert old_number not in lines_reply.text

        revision = await register(clerk, base, sample.eid, 'reopen-exported-adjusted-wage')
        case = SimpleNamespace(sample=sample, original=original, base=base, writer=clerk, revision=revision,
                               additions=additions, url=f"{base}/revisions/{revision['id']}/trial")
        await change_salary(sample, '110000')
        first = ok(await clerk.post(case.url, json={'employee_id': sample.eid}))
        assert first['original_evidence']['bank_export_count'] == 1
        assert first['original_evidence']['payment_status'] == 'unconfirmed'
        assert [row['id'] for row in first['adjustment_review']['rows']] == [supplement['id'], reversal['id']]
        assert [row['decision'] for row in first['adjustment_review']['rows']] == [None, None]
        selection = choices(case, first['adjustment_review']['reference'], decisions)
        preview = ok(await clerk.post(case.url, json=selection))
        review = preview['adjustment_review']
        assert review['complete'] and [row['decision'] for row in review['rows']] == list(decisions)
        [retained] = [row for row, decision in zip(additions, decisions, strict=True) if decision == 'carry']
        new_base_net = original.net_pay + Decimal('9000.00')
        new_final = new_base_net + retained['amount']
        assert Decimal(review['original_final_net']) == old_final
        assert Decimal(review['proposed_final_net']) == new_final
        assert Decimal(preview['net_difference']) == new_final - old_final

        saved = await save_trial(case, selection, preview, 'save-exported-adjusted-wage')
        before = await snapshot(case)
        lock_url = case.url + '/lock'
        receipt = ok(await clerk.post(lock_url, json=lock_request(saved, 'lock-exported-adjusted-wage')))
        assert receipt['status'] == 'locked' and receipt['payment_status'] == 'unconfirmed'
        assert receipt['original_detail_id'] == original.id
        assert Decimal(receipt['net_difference']) == new_final - old_final
        replacement_id = receipt['replacement_detail_id']
        assert replacement_id != original.id

        changed_account = ok(await clerk.put(
            path(sample.eid), json=form(current_number, old_account['version_id']),
        ))['account']
        assert changed_account['version_id'] != old_account['version_id']
        assert changed_account['last_four'] == current_number[-4:]
        independent, login = await sample.login()
        assert login.status_code == 200 and independent.cookies['session_id'] != clerk.cookies['session_id']
        assert not ok(await independent.get('/api/v1/auth/me'))['is_super']
        assert ok(await independent.get(path(sample.eid)))['account'] == changed_account
        committed = await snapshot(case)

        denied = await independent.post(exports_url)
        assert denied.status_code == 409 and denied.json()['code'] == 'BANK_PAYROLL_REVISED_TASK'
        assert 'attachment' not in denied.headers.get('content-disposition', '')
        assert 'spreadsheet' not in denied.headers.get('content-type', '')

        reader, login = await sample.login()
        assert login.status_code == 200 and reader.cookies['session_id'] != independent.cookies['session_id']
        assert await read_receipt(reader, lock_url, sample.eid) == receipt
        assert ok(await reader.get(original_url)) == old_wage
        replacement = ok(await reader.get(f'{ROOT}/details/{replacement_id}'))
        assert Decimal(replacement['tax']) == original.tax + Decimal('1000.00')
        assert Decimal(replacement['net_pay']) == new_base_net
        assert Decimal(replacement['final_net_pay']) == new_final
        expected_adjustments = [(retained['adjust_type'], retained['amount'], retained['reason'])]
        assert rows_with_amounts(replacement['adjustments'], 'type') == expected_adjustments
        [current] = ok(await reader.get(f'{ROOT}/tasks/{original.task_id}/details'))['items']
        assert current['id'] == replacement_id and Decimal(current['final_net_pay']) == new_final
        task, = [row for row in ok(await reader.get(f'{ROOT}/tasks', params={'period': original.period}))
                 if row['id'] == original.task_id]
        assert task['employee_count'] == 1 and Decimal(task['total_net']) == new_final
        assert ok(await reader.get(path(sample.eid)))['account'] == changed_account
        assert ok(await reader.get(exports_url)) == old_history
        historical_reply = await reader.get(lines_url)
        assert ok(historical_reply) == old_lines
        assert old_number not in historical_reply.text and current_number not in historical_reply.text

        assert await snapshot(case) == committed
        old_payroll, _, old_adjustments, _ = before
        payroll, _, adjustments, _ = committed
        assert payroll[0] == old_payroll[0]
        assert [row for row in payroll[1] if row.id != replacement_id] == old_payroll[1]
        assert [row for row in payroll[2] if row.detail_id != replacement_id] == old_payroll[2]
        assert [row for row in adjustments if row.detail_id != replacement_id] == old_adjustments
        [copied] = [row for row in adjustments if row.detail_id == replacement_id]
        assert (copied.adjust_type, copied.amount, copied.reason) == expected_adjustments[0]
        async with sample.factory() as db:
            assert (await db.execute(export_query)).all() == [old_export]
            assert (await db.execute(line_query)).all() == [old_line]
    finally:
        async with sample.factory.begin() as db:
            detail_ids = select(PayrollDetail.id).where(
                PayrollDetail.task_id == original.task_id, PayrollDetail.employee_id == sample.eid,
            )
            await db.execute(delete(PayrollBankExportLine).where(PayrollBankExportLine.export_id.in_(export_ids)))
            await db.execute(delete(PayrollBankExport).where(PayrollBankExport.id.in_(export_ids)))
            await db.execute(delete(PayrollBankAccount).where(PayrollBankAccount.employee_id == sample.eid))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(
                detail_ids.where(PayrollDetail.id != original.id),
            )))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id == original.id))
