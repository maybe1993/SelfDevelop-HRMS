"""年度工资连续两次重开，只供服务器隔离库中的合成工资用例使用。"""

from decimal import Decimal as D

import pytest

from app.models.annual_payment import AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent
from tests.test_annual_payroll_api import annual_api, december
from tests.test_annual_recheck_payroll import reviewed
from tests.test_annual_recovery_payroll import january, original_november, recoverable
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_annual import (
    annual_deductions,
    assert_pay_lines,
    clean_reopen,
    detail_view,
    fresh_admin,
    initial_lock,
    pension_rate,
    read_annual,
    recovery_state,
    reopen,
)
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS,
    VISIBLE,
    lock_request,
    read_receipt,
    register,
    relock_storage,
    save_trial,
)
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions


async def reopen_second(sample, original, first):
    """从当前首版工资重新登记，使用独立请求号并保留前一版回执。"""
    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    identity = await writer.get('/api/v1/auth/me')
    assert identity.status_code == 200, identity.text
    assert identity.json()['is_super'] is False and identity.json()['user_id'] == sample.uid
    reader = await fresh_admin(sample, writer)
    first_views = {detail.id: await detail_view(reader, detail.id) for detail in (original, first)}
    storage_before = await relock_storage(sample, original.task_id)
    [first_revision] = storage_before['revisions']
    assert first_revision.original_detail_id == original.id and first_revision.replacement_detail_id == first.id
    protected_before = await protected_rows(sample)
    annual_before = await read_annual(sample)
    base = f'/api/v1/payroll/tasks/{original.task_id}/reopen'
    params = {'employee_ids': [sample.eid]}
    first_lock_url = f'{base}/revisions/{first_revision.id}/trial/lock'
    first_receipt = await read_receipt(reader, first_lock_url, sample.eid)
    assert first_receipt is not None and first_receipt['replacement_detail_id'] == first.id
    preview = await reader.post(base + '/preview', json=params)
    assert preview.status_code == 200, preview.text
    [target] = preview.json()['items']
    assert (target['detail_id'], target['status'], target['can_register']) == (first.id, 'eligible', True)
    assert target['previous_locks'] == [first_receipt]

    revision = await register(writer, base, sample.eid, f'annual-second-reopen-{first.period}')
    assert revision['id'] != first_revision.id and revision['original_detail_id'] == first.id
    trial_url = f'{base}/revisions/{revision["id"]}/trial'
    lock_url = trial_url + '/lock'
    saved = await save_trial(writer, trial_url, sample.eid, f'annual-second-save-{first.period}')
    assert saved['revision_id'] == revision['id'] and saved['original_detail_id'] == first.id
    assert D(saved['original']['net_pay']) == first.net_pay
    independently_saved = await reader.get(trial_url + '/saved', params={'employee_id': sample.eid})
    assert independently_saved.status_code == 200, independently_saved.text
    assert independently_saved.json()['saved_trial']['id'] == saved['saved_trial']['id']
    assert independently_saved.json()['calculation_ref'] == saved['calculation_ref']
    assert await read_receipt(reader, lock_url, sample.eid) is None
    assert await protected_rows(sample) == protected_before
    assert await read_annual(sample) == annual_before

    payload = lock_request(saved, f'annual-second-lock-{first.period}')
    locked = await writer.post(lock_url, json=payload)
    assert locked.status_code == 200, locked.text
    receipt = locked.json()
    new_id = receipt['replacement_detail_id']
    assert receipt['status'] == 'locked' and receipt['payment_status'] == 'unconfirmed'
    assert receipt['original_detail_id'] == first.id and new_id not in (original.id, first.id)
    reader = await fresh_admin(sample, writer)
    assert await read_receipt(reader, lock_url, sample.eid) == receipt
    assert await read_receipt(reader, first_lock_url, sample.eid) == first_receipt
    for detail_id, old_view in first_views.items():
        assert await detail_view(reader, detail_id) == old_view
    active = await reader.get(f'/api/v1/payroll/tasks/{original.task_id}/details')
    assert active.status_code == 200, active.text
    [shown] = active.json()['items']
    assert (shown['id'], shown['employee_id'], shown['status']) == (new_id, sample.eid, 'locked')

    protected_after = await protected_rows(sample)
    assert protected_after[0] == protected_before[0]
    assert [row for row in protected_after[1] if row.id != new_id] == protected_before[1]
    assert [row for row in protected_after[2] if row.detail_id != new_id] == protected_before[2]
    [new_detail] = [row for row in protected_after[1] if row.id == new_id]
    assert new_detail.original_detail_id == first.id
    assert new_detail.revision_no == first.revision_no + 1 == original.revision_no + 2
    assert D(receipt['net_difference']) == new_detail.net_pay - first.net_pay
    assert D(shown['net_pay']) == new_detail.net_pay and D(shown['tax']) == new_detail.tax
    assert new_detail.annual_payroll_basis['sources']['reopened_from'] == first.annual_payroll_basis['digest']
    [tax_before], [tax_after] = protected_before[3], protected_after[3]
    assert tax_after.id == tax_before.id and tax_after.version == tax_before.version + 1
    assert tax_after.months_paid == tax_before.months_paid
    assert tax_after.cumulative_income == tax_before.cumulative_income + new_detail.gross_pay - first.gross_pay
    assert tax_after.cumulative_tax_paid == tax_before.cumulative_tax_paid + new_detail.tax - first.tax
    assert tax_after.cumulative_special_deduction == (
        tax_before.cumulative_special_deduction + new_detail.si_employee + new_detail.hf_employee
        - first.si_employee - first.hf_employee
    )
    stored_after = await relock_storage(sample, original.task_id)
    assert stored_after['current'] == [
        (new_id if detail_id == first.id else detail_id,) for detail_id, in storage_before['current']
    ]
    assert stored_after['revisions'][0] == first_revision
    _, closed = stored_after['revisions']
    assert (closed.id, closed.review_status, closed.replacement_detail_id) == (revision['id'], 'locked', new_id)
    assert stored_after['generations'][:-1] == storage_before['generations']
    generation = stored_after['generations'][-1]
    assert (generation.cause_revision_id, generation.ledger_version) == (revision['id'], tax_after.version)
    matching = [entry for entry in generation.snapshot['entries'] if entry['period'] == original.period]
    assert len(matching) == 1 and matching[0]['effective_detail_id'] == new_id

    annual_after = await read_annual(sample)
    raw_before, adopted_before, _ = annual_before
    raw_after, adopted_after, annual_state = annual_after
    assert raw_after == raw_before
    assert adopted_after == {
        **adopted_before,
        original.period: {**adopted_before[original.period], 'detail_id': new_id,
                          'basis': new_detail.annual_payroll_basis, 'carry': D(annual_deductions(new_detail)['carry_total'])},
    }
    anchor = adopted_after[original.period]['id']
    [reference] = [row for row in annual_state['previous'] if row['period'] == original.period]
    assert reference == {'id': anchor, 'period': original.period, 'digest': new_detail.annual_payroll_basis['digest']}

    retry = await writer.post(lock_url, json=payload)
    assert retry.status_code == 200 and retry.json() == receipt
    assert await protected_rows(sample) == protected_after
    assert await relock_storage(sample, original.task_id) == stored_after
    assert await read_annual(sample) == annual_after
    return new_detail, reader


async def assert_historical_versions(sample, reader, details, expected_views):
    reader = await fresh_admin(sample, reader)
    for detail, expected in zip(details, expected_views, strict=True):
        assert await detail_view(reader, detail.id) == expected
    return reader


@pytest.mark.asyncio
async def test_second_annual_relock_december_uses_only_latest_november_carry(annual_api):
    sample = annual_api
    async with clean_reopen(sample):
        original = await initial_lock(sample)
        old_admin = await fresh_admin(sample, sample.a)
        old_view = await detail_view(old_admin, original.id)
        await pension_rate(sample, '.02')
        first, first_reader = await reopen(sample, original)
        first_view = await detail_view(first_reader, first.id)
        await pension_rate(sample, '.03')
        second, second_reader = await reopen_second(sample, original, first)
        second_view = await detail_view(second_reader, second.id)
        for detail, carry in ((original, 600), (first, 700), (second, 800)):
            assert (detail.gross_pay, detail.tax, detail.net_pay) == (0, 0, 0)
            assert D(annual_deductions(detail)['carry_total']) == carry
        raw, adopted, annual = await read_annual(sample)
        [stored_november] = raw[AnnualPayrollRecord]
        assert (stored_november.detail_id, stored_november.carry_balance) == (original.id, 600)
        assert adopted['2026-11']['detail_id'] == second.id and (annual['paid'], annual['carry']) == (0, 800)
        from tests.test_annual_opening_native_sources import read
        from app.api.annual_opening_sources import _wage_message
        inspected = await read(sample)
        assert [w['detail_id'] for w in inspected['wages']] == [original.id, first.id, second.id]
        assert not any(w['issues'] or w['can_select_for_opening'] or w['can_confirm_no_annual_income']
                       for w in inspected['wages'])
        old, prior, current = inspected['wages']
        assert len(old['annual_adoptions']) == 1 and not prior['annual_adoptions'] and not current['annual_adoptions']
        assert old['replaced_by'] == prior['replaced_by'] == second.id
        assert prior['prior_annual_id'] == current['prior_annual_id'] == stored_november.id
        assert '已沿用原单' in _wage_message(current)
        assert await read_annual(sample) == (raw, adopted, annual)


        await pension_rate(sample, '.01')
        await december(sample)
        payment = await initial_lock(sample, '2026-12')
        assert (payment.gross_pay, payment.tax, payment.net_pay) == (20000, 258, 18342)
        assert D(payment.annual_payroll_basis['prior_carry']) == 800
        assert payment.annual_payroll_basis['previous'] == annual['previous']
        allocations = annual_deductions(payment)
        november_rows = [row for row in allocations['applied'] if row['source']['period'] == '2026-11']
        assert sum(D(row['applied']) for row in november_rows) == 800
        assert D(allocations['applied_total']) == 1400 and D(allocations['carry_total']) == 0
        reader = await assert_historical_versions(
            sample, second_reader, (original, first, second), (old_view, first_view, second_view),
        )
        await assert_pay_lines(reader, payment, {'ANN': D(20000), 'PRIOR': D(800), 'SIHF': D(600)})
        final_raw, final_adopted, final_annual = await read_annual(sample)
        assert final_raw[AnnualPayrollRecord][:-1] == raw[AnnualPayrollRecord]
        assert final_adopted['2026-11'] == adopted['2026-11']
        assert final_adopted['2026-12']['detail_id'] == payment.id
        assert (final_annual['paid'], final_annual['carry']) == (20000, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['payroll_repayment', 'payroll_refund'])
async def test_second_annual_relock_preserves_original_recovery_and_january_adopts_latest_balance(recoverable, action):
    sample = recoverable
    refund = action == 'payroll_refund'
    async with clean_reopen(sample):
        if refund:
            await reviewed(sample)
            rates, nets, carries = ('.02', '.03'), (1020, 920, 820), (0, 0, 0)
            line, line_amount, total = 'REFUND', D(-20), 'annual_refund_total'
        else:
            rates, nets, carries = ('0', '.02'), (0, 0, 0), (600, 500, 700)
            line, line_amount, total = 'RECOVERY', D(50), 'annual_recovery_total'
        original = await initial_lock(sample, '2026-12')
        old_admin = await fresh_admin(sample, sample.a)
        old_view = await detail_view(old_admin, original.id)
        original_debt = await recovery_state(sample, old_admin)
        original_raw, _, _ = await read_annual(sample)
        [original_event] = [event for event in original_debt['events'] if event['action'] == action]
        assert original_event['reference'] == f'payroll-detail:{original.id}'
        assert D(original_event['amount']) == abs(line_amount)

        await pension_rate(sample, rates[0])
        first, first_reader = await reopen(sample, original)
        first_view = await detail_view(first_reader, first.id)
        assert await recovery_state(sample, first_reader) == original_debt
        await pension_rate(sample, rates[1])
        second, second_reader = await reopen_second(sample, original, first)
        second_view = await detail_view(second_reader, second.id)
        assert await recovery_state(sample, second_reader) == original_debt
        raw, adopted, annual = await read_annual(sample)
        assert raw == original_raw
        assert adopted['2026-12']['detail_id'] == second.id
        assert (annual['paid'], annual['carry']) == (200, carries[-1])
        original_recovery = original.annual_payroll_basis['sources']['recovery']
        for detail, net, carry in zip((original, first, second), nets, carries, strict=True):
            assert (detail.tax, detail.net_pay) == (0, net)
            source = detail.annual_payroll_basis['sources']
            assert (source.get('recovery') or source['retained_recovery']) == original_recovery
            assert D(original_recovery[total]) == abs(line_amount)
            assert D(source['allocation']['carry_total']) == carry
            explanation = await assert_pay_lines(second_reader, detail, {line: line_amount})
            assert D(explanation['annual_refund_total' if refund else 'recovery_total']) == abs(line_amount)

        await pension_rate(sample, '.01')
        await january(sample)
        next_wage = await initial_lock(sample, '2027-01')
        proof = next_wage.annual_payroll_basis
        recovery = proof['sources']['recovery']
        assert proof['previous'] == annual['previous']
        assert D(proof['prior_carry']) == carries[-1]
        assert D(recovery['annual_refund_total']) == 0
        assert D(recovery['annual_recovery_total']) == (0 if refund else 20)
        assert D(annual_deductions(next_wage)['carry_total']) == (0 if refund else 520)
        assert (next_wage.gross_pay, next_wage.tax, next_wage.net_pay) == (800, 0, 200 if refund else 0)
        reader = await assert_historical_versions(
            sample, second_reader, (original, first, second), (old_view, first_view, second_view),
        )
        debt = await recovery_state(sample, reader)
        final_raw, final_adopted, final_annual = await read_annual(sample)
        assert final_raw[AnnualPayrollRecord][:-1] == raw[AnnualPayrollRecord]
        assert final_adopted['2026-12'] == adopted['2026-12']
        assert final_adopted['2027-01']['detail_id'] == next_wage.id
        # read_annual 的已发合计按 2026 年统计，待扣余额跨年延续。
        assert (final_annual['paid'], final_annual['carry']) == (200, 0 if refund else 520)
        if refund:
            assert debt == original_debt
            assert final_raw[AnnualRecoveryEvent] == raw[AnnualRecoveryEvent]
        else:
            assert (debt['balance']['payroll_collected'], debt['balance']['remaining']) == ('70.00', '0.00')
            assert final_raw[AnnualRecoveryEvent][:-1] == raw[AnnualRecoveryEvent]
            event = final_raw[AnnualRecoveryEvent][-1].event
            assert (event['action'], event['reference'], D(event['amount'])) == (
                action, f'payroll-detail:{next_wage.id}', D(20),
            )
        assert await original_november(sample) == sample.original_november
