"""服务器隔离库的年度工资重开、次月接续及既有收退款专项。"""

from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models.annual_payment import AnnualBalanceEvent, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.system import Employee
from app.services.annual_payment_ledger import history
from tests.test_annual_payroll_api import annual_api, december, trial
from tests.test_annual_recheck_payroll import reviewed
from tests.test_annual_recovery_payroll import original_november, recoverable
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS,
    VISIBLE,
    lock_request,
    read_receipt,
    register,
    relock_storage,
    remove_synthetic_history,
    save_trial,
)
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions


@asynccontextmanager
async def clean_reopen(sample):
    try:
        yield
    finally:
        async with sample.factory.begin() as db:
            await remove_synthetic_history(db, sample.eid)
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.employee_id == sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))


async def read_annual(sample, *, all_terms=False):
    async with sample.factory() as db:
        originals = {}
        for model in (AnnualPayrollRecord, AnnualBalanceEvent, AnnualRecoveryRegistration, AnnualRecoveryEvent):
            statement = select(model.__table__).where(model.employee_id == sample.eid).order_by(model.id)
            originals[model] = (await db.execute(statement)).all()
        state = await history(db, sample.eid, 2026)
        adopted = {
            row.period: dict(id=row.id, detail_id=row.detail_id, basis=row.basis, carry=row.carry_balance)
            for term in ([*state['prior_terms'], state] if all_terms else [state]) for row in term['rows']
        }
        return originals, adopted, {key: state[key] for key in ('previous', 'paid', 'carry')}


async def pension_rate(sample, rate):
    """修改该演示员工独占的缴费政策，费率差 1 个百分点对应 100 元。"""
    async with sample.factory.begin() as db:
        statement = select(SiPolicyRate).join(SiPolicy).join(
            EmployeeInsurance, EmployeeInsurance.policy_id == SiPolicy.id,
        ).join(Employee, Employee.id == EmployeeInsurance.employee_id).where(
            Employee.id == sample.eid, Employee.employee_no == SiPolicy.code,
            Employee.employee_no.startswith('PT-'), Employee.name == '工资事务合成员工',
            SiPolicyRate.kind == 'pension',
        )
        change = (await db.execute(statement)).scalar_one()
        change.employee_rate = D(rate)


async def initial_lock(sample, period='2026-11'):
    response = await trial(sample, period=period)
    assert response.status_code == 200, response.text
    return await _lock(sample, response.json()['task_id'])


async def detail_view(client, detail_id):
    response = await client.get(f'/api/v1/payroll/details/{detail_id}')
    assert response.status_code == 200, response.text
    return response.json()


async def fresh_admin(sample, writer):
    reader, logged = await sample.login(is_admin=True)
    assert logged.status_code == 200, logged.text
    assert reader.cookies['session_id'] != writer.cookies['session_id']
    return reader


async def reopen(sample, original):
    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    identity = (await writer.get('/api/v1/auth/me')).json()
    assert identity['is_super'] is False and identity['user_id'] == sample.uid
    reader = await fresh_admin(sample, writer)
    old_view = await detail_view(reader, original.id)
    before = await protected_rows(sample)
    annual_before = await read_annual(sample, all_terms=True)
    base = f'/api/v1/payroll/tasks/{original.task_id}/reopen'
    entry = await register(writer, base, sample.eid, f'annual-reopen-{original.period}')
    assert entry['original_detail_id'] == original.id
    trial_url = f'{base}/revisions/{entry["id"]}/trial'
    lock_url = trial_url + '/lock'
    saved = await save_trial(writer, trial_url, sample.eid, f'annual-save-{original.period}')
    assert await read_receipt(reader, lock_url, sample.eid) is None
    assert await protected_rows(sample) == before
    assert await read_annual(sample, all_terms=True) == annual_before
    saved_storage = await relock_storage(sample, original.task_id)

    payload = lock_request(saved, f'annual-relock-{original.period}')
    locked = await writer.post(lock_url, json=payload)
    assert locked.status_code == 200, locked.text
    receipt = locked.json()
    new_id = receipt['replacement_detail_id']
    assert receipt['status'] == 'locked'
    assert receipt['original_detail_id'] == original.id and new_id != original.id

    reader = await fresh_admin(sample, writer)
    assert await read_receipt(reader, lock_url, sample.eid) == receipt
    assert await detail_view(reader, original.id) == old_view
    current = await reader.get(f'/api/v1/payroll/tasks/{original.task_id}/details')
    assert current.status_code == 200, current.text
    [shown] = current.json()['items']
    assert (shown['id'], shown['employee_id'], shown['status']) == (new_id, sample.eid, 'locked')

    after = await protected_rows(sample)
    assert after[0] == before[0]
    assert [row for row in after[1] if row.id != new_id] == before[1]
    assert [row for row in after[2] if row.detail_id != new_id] == before[2]
    [replacement] = [row for row in after[1] if row.id == new_id]
    assert replacement.original_detail_id == original.id
    assert replacement.revision_no == original.revision_no + 1
    assert replacement.locked_at == datetime.fromisoformat(receipt['locked_at'])
    assert D(receipt['net_difference']) == replacement.net_pay - original.net_pay
    assert D(shown['net_pay']) == replacement.net_pay and D(shown['tax']) == replacement.tax

    [before_tax], [after_tax] = before[3], after[3]
    assert after_tax.id == before_tax.id and after_tax.version == before_tax.version + 1
    assert after_tax.months_paid == before_tax.months_paid
    assert after_tax.cumulative_tax_paid == before_tax.cumulative_tax_paid + replacement.tax - original.tax
    old_contribution = original.si_employee + original.hf_employee
    new_contribution = replacement.si_employee + replacement.hf_employee
    assert after_tax.cumulative_special_deduction == before_tax.cumulative_special_deduction + new_contribution - old_contribution
    posted = await relock_storage(sample, original.task_id)
    assert posted['current'] == [
        (new_id if detail_id == original.id else detail_id,) for detail_id, in saved_storage['current']
    ]
    assert posted['generations'][:-1] == saved_storage['generations']
    generation = posted['generations'][-1]
    assert generation.cause_revision_id == entry['id'] and generation.ledger_version == after_tax.version
    effective = {row['period']: row['effective_detail_id'] for row in generation.snapshot['entries']}
    assert effective[original.period] == new_id
    [closed] = posted['revisions']
    assert (closed.review_status, closed.replacement_detail_id) == ('locked', new_id)

    annual_after = await read_annual(sample, all_terms=True)
    old_records, old_adopted, _ = annual_before
    new_records, new_adopted, _ = annual_after
    assert old_records == new_records
    assert old_adopted.keys() == new_adopted.keys()
    assert old_adopted[original.period]['id'] == new_adopted[original.period]['id']
    assert old_adopted[original.period]['detail_id'] == original.id
    assert new_adopted[original.period]['detail_id'] == new_id
    assert new_adopted[original.period]['basis'] == replacement.annual_payroll_basis
    assert new_adopted[original.period]['carry'] == D(annual_deductions(replacement)['carry_total'])
    assert {
        key: value for key, value in old_adopted.items() if key != original.period
    } == {
        key: value for key, value in new_adopted.items() if key != original.period
    }

    retry = await writer.post(lock_url, json=payload)
    assert retry.status_code == 200 and retry.json() == receipt
    assert await protected_rows(sample) == after
    assert await relock_storage(sample, original.task_id) == posted
    assert await read_annual(sample, all_terms=True) == annual_after
    return replacement, reader


def annual_deductions(detail):
    return detail.annual_payroll_basis['sources']['allocation']


async def assert_pay_lines(reader, detail, expected):
    view = await detail_view(reader, detail.id)
    amounts = {item['code']: D(item['amount']) for item in view['items']}
    assert {code: amounts[code] for code in expected} == expected
    return view['annual_explanation']


@pytest.mark.asyncio
async def test_rehire_original_advance_and_receipts_remain_in_previous_term(annual_api):
    from datetime import date
    from app.models.hr import LifecycleEvent
    from tests.test_annual_payroll_api import (
        record_yearly_pay_departure, start_new_quarterly_term, save_quarterly_salary, plan, lock,
    )

    s = annual_api
    s.balance_path = f'/api/v1/payroll/annual-balances/{s.eid}'
    archive = dict(prior_period='2026-11')

    async def prior(reader):
        response = await reader.get(s.balance_path, params=archive)
        assert response.status_code == 200, response.text
        return response.json()

    async with clean_reopen(s):
        try:
            await save_quarterly_salary(s, '2026-11-01', '3600')
            await plan(s)
            await record_yearly_pay_departure(s, date(2026, 11, 1))
            first = await initial_lock(s)
            # 年薪 3600，11 月计薪 20 天，应发 200。缴费 600，垫付个人社保 400。
            assert first.gross_pay == 200 and first.net_pay == 0
            assert first.si_employee == 500 and first.hf_employee == 100
            advance = await social_balance(s)
            assert D(advance['remaining']) == 400
            for args in [(), ('receipt', '150', 'before-return', '原任期归还凭据')]:
                saved = await s.a.post(s.balance_path, json=await body(s, *args))
                assert saved.status_code == 201, saved.text
            await start_new_quarterly_term(s)
            before = await prior(s.b)
            assert before['can_review']
            new, reader = await reopen(s, first)
            assert new.gross_pay == 30200 and new.net_pay == new.gross_pay - new.tax - 200
            assert new.si_employee == 500 and new.hf_employee == 100
            shown = await detail_view(reader, new.id)
            explanation = shown['annual_explanation']
            assert explanation['prior_advances'] == [dict(category='social_insurance', amount='400.00')]
            assert D(explanation['carry_total']) == 0 and D(explanation['applied_total']) == 200
            assert [D(line['amount']) for line in shown['items'] if line['code'] == 'SIHF'] == [D('200')]
            assert await prior(reader) == before
            active = (await reader.get(s.balance_path)).json()
            assert not active['events'] and not active['state']['balances']
            receipt = dict(expected_configuration_token=before['configuration_token'], request_key='after-return',
                           source_id=advance['source_id'], action='receipt', amount='50.00', reason='归还部分垫付款',
                           reference='原任期再次归还凭据', effective_period='2026-12')
            assert (await s.a.post(s.balance_path, json=receipt)).status_code == 409
            assert await prior(reader) == before
            assert (await s.a.post(s.balance_path, json=receipt | archive)).status_code == 201
            assert (await s.a.post(s.balance_path, json=receipt | archive)).json()['idempotent']
            assert (await s.a.post(s.balance_path, json=receipt)).status_code == 409
            after = await prior(reader)
            assert after['events'][:-1] == before['events']
            [remaining] = after['state']['balances']
            assert D(remaining['received']) == 200 and D(remaining['remaining']) == 200
            assert (await reader.get(s.balance_path)).json() == active
            assert await detail_view(reader, new.id) == shown
            hidden = await role_login(s, ['payroll:read'], {})
            hidden_view = await detail_view(hidden, new.id)
            assert hidden_view['annual_explanation']['prior_advances'][0]['amount'] == '***'
            assert (await hidden.get(s.balance_path, params=archive)).status_code == 403
            await december(s)
            result = await trial(s, period='2026-12')
            assert result.status_code == 200, result.text
            december_id = result.json()['task_id']
            next_pay = await get_detail(s, december_id)
            assert next_pay.gross_pay == 0 and next_pay.net_pay == 0
            assert D(annual_deductions(next_pay)['carry_total']) == 600
            assert (await lock(s, december_id)).status_code == 200
            assert await prior(reader) == after
        finally:
            async with s.factory.begin() as db:
                await db.execute(delete(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id == s.eid))
                await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
async def test_reopen_after_same_month_rehire_settles_both_terms_once(annual_api):
    """先锁离职工资，再在同一月返聘。原记录仍能查，重算只补两版差额。"""
    from datetime import date
    from app.models.hr import LifecycleEvent
    from app.models.payroll import PayslipIssue, TaxLedger
    from tests.rbac_client import patch_user
    from tests.test_annual_payroll_api import record_yearly_pay_departure, start_new_quarterly_term

    s = annual_api
    async with clean_reopen(s):
        try:
            await record_yearly_pay_departure(s, date(2026, 11, 1))
            old = await initial_lock(s)
            assert old.gross_pay == D('6666.67') and old.si_employee + old.hf_employee == 600
            before = await detail_view(s.b, old.id)
            await start_new_quarterly_term(s)
            current, reader = await reopen(s, old)
            assert current.gross_pay == D('36666.67')
            assert current.si_employee + current.hf_employee == 600
            assert await detail_view(reader, old.id) == before
            new_view = await detail_view(reader, current.id)
            terms = [
                dict(start='2026-11-01', end='2026-11-20', amount='6666.67'),
                dict(start='2026-11-16', end='2026-11-30', amount='30000.00'),
            ]
            assert new_view['annual_explanation']['employment_terms'] == terms
            issue = await reader.post(f'/api/v1/payroll/tasks/{old.task_id}/issue-payslips', json={})
            assert issue.status_code == 409 and issue.json()['code'] == 'PAYROLL_REVISED_TASK_ISSUE_REVIEW'
            # 已修订的工资须逐人发放。独立登录核对整批发放确实没有产生工资条。
            assert (await patch_user(s.a, s.uid, dict(employee_id=s.eid))).status_code == 200
            first_login = await role_login(s, ['portal:access'], {})
            assert (await first_login.get('/api/v1/payroll/my/payslips')).json() == []
            async with s.factory() as db:
                assert await db.scalar(select(PayslipIssue.id).where(PayslipIssue.employee_id == s.eid)) is None
            issued = await reader.post(f'/api/v1/payroll/details/{current.id}/payslip')
            assert issued.status_code == 201 and issued.json()['already_issued'] is False, issued.text
            retry = await reader.post(f'/api/v1/payroll/details/{current.id}/payslip')
            assert retry.status_code == 201 and retry.json()['already_issued'] is True
            assert retry.json()['payslip_id'] == issued.json()['payslip_id']
            worker = await role_login(s, ['portal:access'], {})
            mine = await worker.get(f'/api/v1/payroll/my/payslips/{current.id}')
            assert mine.status_code == 200, mine.text
            assert mine.json()['annual_explanation']['employment_terms'] == terms
            assert D(mine.json()['gross_pay']) == D('36666.67')
            assert (await worker.get(f'/api/v1/payroll/my/payslips/{old.id}')).status_code in (403, 404)
            async with s.factory() as db:
                issues = await db.scalars(select(PayslipIssue.detail_id).where(PayslipIssue.employee_id == s.eid))
                assert issues.all() == [current.id]
                ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
                assert ledger.version == 2 and ledger.months_paid == int(current.period[5:])
                assert ledger.cumulative_income == current.gross_pay
                assert ledger.cumulative_special_deduction == 600
            # 下月只从新任期接续，11 月的两笔集中款均不得再发。
            async with s.factory() as db:
                ledger_state = await history(db, s.eid, 2026)
                assert ledger_state['paid'] == D('30000.00') and ledger_state['carry'] == 0
            await december(s)
            following = await trial(s, period='2026-12')
            assert following.status_code == 200, following.text
            from tests.test_annual_payroll_api import lock
            december_id = following.json()['task_id']
            december_draft = await get_detail(s, december_id)
            assert december_draft.gross_pay == 0
            assert december_draft.annual_payroll_basis['concentrated_amount'] == '0.00'
            accepted = await lock(s, december_id)
            assert accepted.status_code == 200, accepted.text
            async with s.factory() as db:
                following_state = await history(db, s.eid, 2026)
                assert following_state['paid'] == D('30000.00')
                assert [row.period for row in following_state['rows']] == ['2026-11', '2026-12']
        finally:
            async with s.factory.begin() as db:
                await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
async def test_reopen_unpaid_annual_month_changes_carry_and_december_adopts_effective_month_once(annual_api):
    sample = annual_api
    async with clean_reopen(sample):
        november = await initial_lock(sample)
        assert (november.gross_pay, november.tax, november.net_pay) == (0, 0, 0)
        assert D(annual_deductions(november)['carry_total']) == 600

        await pension_rate(sample, '.02')
        current, reader = await reopen(sample, november)
        assert (current.gross_pay, current.tax, current.net_pay) == (0, 0, 0)
        assert current.annual_payroll_basis['concentrated_amount'] == '0.00'
        assert D(annual_deductions(current)['carry_total']) == 700
        assert D((await detail_view(reader, current.id))['annual_explanation']['carry_total']) == D('700.00')
        originals, adopted, annual = await read_annual(sample)
        assert annual['paid'] == 0 and annual['carry'] == 700
        assert originals[AnnualPayrollRecord][0].carry_balance == 600

        await pension_rate(sample, '.01')
        await december(sample)
        payment = await initial_lock(sample, '2026-12')
        assert (payment.gross_pay, payment.tax, payment.net_pay) == (20000, 261, 18439)
        allocation = annual_deductions(payment)
        assert D(payment.annual_payroll_basis['prior_carry']) == 700
        assert D(allocation['applied_total']) == 1300 and D(allocation['carry_total']) == 0
        assert sum(D(row['applied']) for row in allocation['applied'] if row['source']['period'] == '2026-11') == 700
        assert payment.annual_payroll_basis['previous'] == annual['previous']
        [reference] = annual['previous']
        assert reference['id'] == adopted['2026-11']['id']
        assert reference['digest'] == current.annual_payroll_basis['digest']
        reader = await fresh_admin(sample, reader)
        await assert_pay_lines(reader, payment, {'ANN': D(20000), 'PRIOR': D(700), 'SIHF': D(600)})

        final_originals, final_adopted, final_annual = await read_annual(sample)
        assert final_originals[AnnualPayrollRecord][:-1] == originals[AnnualPayrollRecord]
        assert final_adopted['2026-11'] == adopted['2026-11']
        assert final_adopted['2026-12']['detail_id'] == payment.id
        assert list(final_adopted) == ['2026-11', '2026-12']
        assert (final_annual['paid'], final_annual['carry']) == (20000, 0)
        [tax] = (await protected_rows(sample))[3]
        assert (tax.cumulative_income, tax.cumulative_special_deduction, tax.cumulative_tax_paid) == (20000, 1300, 261)

        base = f'/api/v1/payroll/tasks/{november.task_id}/reopen'
        before = await protected_rows(sample)
        storage = await relock_storage(sample, november.task_id)
        denied = await sample.a.post(base + '/revisions', json={
            'employee_id': sample.eid, 'reason': '检查已有较晚年度采用月', 'request_key': 'reject-earlier-annual',
        })
        assert denied.status_code == 409, denied.text
        reader = await fresh_admin(sample, sample.a)
        preview = await reader.post(base + '/preview', json={'employee_ids': [sample.eid]})
        assert preview.status_code == 200, preview.text
        [target] = preview.json()['items']
        assert (target['detail_id'], target['can_register']) == (current.id, False)
        assert await protected_rows(sample) == before
        assert await relock_storage(sample, november.task_id) == storage
        assert await read_annual(sample) == (final_originals, final_adopted, final_annual)


@pytest.mark.asyncio
async def test_reopen_annual_payment_month_deducts_prior_balance_and_counts_payment_once(annual_api):
    sample = annual_api
    async with clean_reopen(sample):
        november = await initial_lock(sample)
        assert D(annual_deductions(november)['carry_total']) == 600
        await december(sample)
        december_original = await initial_lock(sample, '2026-12')
        assert (december_original.gross_pay, december_original.tax, december_original.net_pay) == (20000, 264, 18536)

        await pension_rate(sample, '.02')
        current, reader = await reopen(sample, december_original)
        assert (current.gross_pay, current.tax, current.net_pay) == (20000, 261, 18439)
        proof = current.annual_payroll_basis
        assert proof['previous'] == december_original.annual_payroll_basis['previous']
        assert D(proof['prior_carry']) == 600 and D(proof['incurred_deductions']) == 700
        original_applied = annual_deductions(december_original)['applied']
        revised_applied = annual_deductions(current)['applied']
        assert [row for row in revised_applied if row['source']['period'] == '2026-11'] == [
            row for row in original_applied if row['source']['period'] == '2026-11'
        ]
        assert sum(D(row['applied']) for row in revised_applied if row['source']['period'] == '2026-11') == 600
        statement = await assert_pay_lines(reader, current, {'ANN': D(20000), 'PRIOR': D(600), 'SIHF': D(700)})
        assert D(statement['applied_total']) == 1300 and D(statement['carry_total']) == 0
        _, adopted, annual = await read_annual(sample)
        assert [row['detail_id'] for row in adopted.values()] == [november.id, current.id]
        assert (annual['paid'], annual['carry']) == (20000, 0)


async def recovery_state(sample, client):
    response = await client.get(sample.recovery_path, params={'year': 2026})
    assert response.status_code == 200, response.text
    [book] = response.json()['books']
    return book['state']


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['payroll_refund', 'payroll_repayment'])
async def test_reopen_annual_recovery_month_reuses_the_existing_wage_event(recoverable, action):
    sample = recoverable
    async with clean_reopen(sample):
        if action == 'payroll_refund':
            await reviewed(sample)
            original_net, expected_net, rate, code, amount, carry = 1020, 920, '.02', 'REFUND', -20, 0
            explanation_key, total_key = 'annual_refund_total', 'annual_refund_total'
        else:
            original_net, expected_net, rate, code, amount, carry = 0, 0, '0', 'RECOVERY', 50, 500
            explanation_key, total_key = 'recovery_total', 'annual_recovery_total'
        original = await initial_lock(sample, '2026-12')
        assert original.tax == 0 and original.net_pay == original_net
        debt_before = await recovery_state(sample, sample.a)
        assert [event['action'] for event in debt_before['events']].count(action) == 1
        balance = debt_before['balance']
        if action == 'payroll_refund':
            assert (balance['received'], balance['payroll_refunded'], balance['refund_due']) == ('60.00', '20.00', '0.00')
        else:
            assert (balance['payroll_collected'], balance['remaining']) == ('50.00', '20.00')

        await pension_rate(sample, rate)
        current, reader = await reopen(sample, original)
        assert current.tax == 0 and current.net_pay == expected_net
        assert D(annual_deductions(current)['carry_total']) == carry
        original_recovery = original.annual_payroll_basis['sources']['recovery']
        current_recovery = current.annual_payroll_basis['sources']['retained_recovery']
        assert D(current_recovery[total_key]) == D(original_recovery[total_key]) == abs(amount)
        statement = await assert_pay_lines(reader, current, {code: D(amount)})
        assert D(statement[explanation_key]) == abs(amount)
        assert await recovery_state(sample, reader) == debt_before
        assert await original_november(sample) == sample.original_november
        raw, adopted, annual = await read_annual(sample)
        events = [row.event for row in raw[AnnualRecoveryEvent] if row.event['action'] == action]
        assert len(events) == 1 and events[0]['reference'] == f'payroll-detail:{original.id}'
        assert list(adopted) == ['2026-11', '2026-12']
        assert (annual['paid'], annual['carry']) == (200, carry)


from tests.test_annual_balances_api import balances, body, social_balance
from tests.test_annual_payroll_api import get_detail


@pytest.mark.asyncio
async def test_reopen_keeps_manual_balance_receipt_and_refuses_older_draft(balances):
    s = balances
    async with clean_reopen(s):
        original = await get_detail(s, s.tids[0])
        async def set_active(active):
            async with s.factory.begin() as db:
                person = await db.get(Employee, s.eid)
                person.status = 'active' if active else 'left'
                person.leave_date = None if active else datetime.fromisoformat('2026-11-30T00:00:00+00:00')

        for args in [(), ('receipt', '100', 'receipt1', '首次归还记录')]:
            assert (await s.a.post(s.balance_path, json=await body(s, *args))).status_code == 201
        await set_active(True)
        await pension_rate(s, '.02')
        writer = await role_login(s, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
        base = f'/api/v1/payroll/tasks/{original.task_id}/reopen'
        entry = await register(writer, base, s.eid, 'annual-manual-reopen')
        url = f'{base}/revisions/{entry["id"]}/trial'
        stale = await save_trial(writer, url, s.eid, 'annual-manual-save')
        await set_active(False)
        more = await body(s, 'receipt', '50', 'receipt2', '第二次归还记录')
        assert (await s.a.post(s.balance_path, json=more)).status_code == 201
        await set_active(True)
        before = await protected_rows(s)
        old = await read_annual(s)
        assert old[2]['carry'] == 450
        denied = await writer.post(url + '/lock', json=lock_request(stale, 'manual-stale'))
        assert denied.status_code == 409, denied.text
        reader = await fresh_admin(s, writer)
        assert await read_receipt(reader, url + '/lock', s.eid) is None
        assert await protected_rows(s) == before and await read_annual(s) == old
        current = await save_trial(writer, url, s.eid, 'annual-manual-save2')
        locked = await writer.post(url + '/lock', json=lock_request(current, 'manual-current'))
        assert locked.status_code == 200, locked.text
        assert await read_receipt(reader, url + '/lock', s.eid) == locked.json()
        records, _, state = await read_annual(s)
        assert records == old[0] and state['carry'] == 550
        balance = await social_balance(s)
        assert D(balance['received']) == 150 and D(balance['remaining']) == 450


async def confirm_rehire_salary(s, annual_salary):
    from tests.test_annual_payroll_api import plan
    path = f'/api/v1/hr/employees/{s.eid}'
    current = await s.a.get(path + '/salary-profiles')
    saved = await s.a.put(path + '/salary-profile', json=dict(
        expected_configuration_token=current.json()['configuration_token'], effective_from='2026-12-01',
        monthly_salary=None, annual_salary=annual_salary, annual_payout_mode='quarterly', monthly_payout_ratio='1'))
    assert saved.status_code == 200, saved.text
    refused = await trial(s, period='2026-12')
    assert refused.status_code == 409 and '年度发放计划' in refused.text, refused.text
    await plan(s)


@pytest.mark.asyncio
@pytest.mark.parametrize('rate,remaining,reviewed', [('.00', 250, 250), ('.02', 450, 350)])
async def test_rehire_restarts_payroll_without_prior_receipts_or_debt(balances, rate, remaining, reviewed):
    """返聘工资不抵旧账。上次任职仍可单独收款，原工资和个税保留。"""
    from app.models.hr import LifecycleEvent
    from tests.test_annual_balances_api import recover_housing

    s = balances
    async with clean_reopen(s):
        original = await get_detail(s, s.tids[0])
        for args in [('recover', '400', 'social-review'), ('receipt', '150', 'received', '返聘前收款记录'),
                     ('waive', '100', 'waived')]:
            saved = await s.a.post(s.balance_path, json=await body(s, *args))
            assert saved.status_code == 201, saved.text
        await recover_housing(s)
        initial = (await s.a.get(s.balance_path)).json()
        assert len(initial['events']) == 4
        assert sum(D(row['remaining']) for row in initial['state']['balances']) == 350

        # 沿用原测试的在职重开准备。重锁后另走人事系统的离职和返聘入口。
        async with s.factory.begin() as db:
            employee = await db.get(Employee, s.eid)
            employee.status = 'active'
            employee.leave_date = None
        await pension_rate(s, rate)
        replacement, reader = await reopen(s, original)
        assert D(annual_deductions(replacement)['carry_total']) == remaining + 250
        await pension_rate(s, '.01')
        path = f'/api/v1/hr/employees/{s.eid}/lifecycle'
        try:
            left = await s.a.post(path, json={'action': 'resign', 'effective_date': '2026-11-30',
                                             'last_pay_date': '2026-11-30', 'reason': '演示原任期结束'})
            assert left.status_code == 200 and left.json()['status_after'] == 'left', left.text
            returned = await s.a.post(path, json={'action': 'rehire', 'effective_date': '2026-12-01',
                                                  'reason': '检查重新入职后原收据和余额'})
            assert returned.status_code == 200 and returned.json()['status_after'] == 'probation', returned.text
            await december(s)
            ledger = await read_annual(s)
            assert ledger[1] == {} and ledger[2] == dict(carry=0, paid=0, previous=[])
            balance = (await reader.get(s.balance_path)).json()
            assert balance['events'] == [] and balance['can_review'] is False
            assert balance['state'] is None and balance['prior_periods'] == ['2026-11']
            archive = {'prior_period': '2026-11'}
            past = (await reader.get(s.balance_path, params=archive)).json()
            assert past['events'] == initial['events'] and past['can_review'] is True
            rows = past['state']['balances']
            assert sum(D(row['remaining']) for row in rows) == remaining
            assert sum(D(row['recoverable']) for row in rows) == reviewed

            frozen = await protected_rows(s)
            refused = await trial(s, period='2026-12')
            assert refused.status_code == 409 and '返聘日' in refused.text, refused.text
            await confirm_rehire_salary(s, '120000')
            assert await protected_rows(s) == frozen
            payment = await initial_lock(s, '2026-12')
            proof = payment.annual_payroll_basis
            assert D(proof['prior_carry']) == 0 and proof['previous'] == []
            assert proof['sources']['context']['rehire_date'] == '2026-12-01'
            applied = annual_deductions(payment)
            assert D(applied['applied_total']) == 600 and D(applied['carry_total']) == 0
            assert all(r['source']['period'] == '2026-12' for r in applied['applied'])
            reread = await fresh_admin(s, s.a)
            await assert_pay_lines(reread, payment, {'PRIOR': D(0), 'SIHF': D(600), 'ANN': D(10000)})
            final = (await reread.get(s.balance_path)).json()
            assert final['events'] == []
            assert all(D(r['remaining']) == 0 for r in final['state']['balances'])
            posted, adopted, state = await read_annual(s)
            assert posted[AnnualBalanceEvent] == ledger[0][AnnualBalanceEvent]
            assert posted[AnnualPayrollRecord][:-1] == ledger[0][AnnualPayrollRecord]
            assert list(adopted) == ['2026-12'] and state['carry'] == 0 and state['paid'] == 10000
            assert (await reread.get(s.balance_path, params=archive)).json() == past
            frozen = await protected_rows(s)
            payload = dict(expected_configuration_token=past['configuration_token'], request_key='after-return',
                           source_id=next(b['source_id'] for b in rows if D(b['recoverable']) >= 20),
                           action='receipt', amount='20.00', reason='返聘后单独核对原任期',
                           reference='返聘后原任期还款记录', effective_period='2026-12')
            assert (await s.a.post(s.balance_path, json=payload)).status_code == 409
            assert (await reread.get(s.balance_path, params=archive)).json() == past
            payload.update(archive)
            saved = await s.a.post(s.balance_path, json=payload)
            assert saved.status_code == 201, saved.text
            assert (await s.a.post(s.balance_path, json=payload)).json()['idempotent']
            assert (await s.a.post(s.balance_path, json=payload | {'prior_period': None})).status_code == 409
            after = (await reread.get(s.balance_path, params=archive)).json()
            assert after['events'][:-1] == initial['events']
            assert sum(D(b['remaining']) for b in after['state']['balances']) == remaining - 20
            assert (await reread.get(s.balance_path)).json() == final
            assert await protected_rows(s) == frozen
            confirmed, current, actual = await read_annual(s)
            assert confirmed[AnnualPayrollRecord] == posted[AnnualPayrollRecord]
            assert current == adopted and actual == state
        finally:
            async with s.factory.begin() as db:
                await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))


@pytest.mark.asyncio
@pytest.mark.parametrize('action,amount', [('receipt', '50.00'), ('prior_refund', '20.00')])
async def test_rehire_previous_recovery_stays_outside_salary(recoverable, action, amount):
    from app.models.hr import LifecycleEvent
    from tests.test_annual_recheck_payroll import configure, reviewed
    from tests.test_annual_recovery_payroll import debt, receipt

    s = recoverable
    if action == 'prior_refund':
        await reviewed(s)
    else:
        await configure(s)
        assert (await receipt(s, '20')).status_code == 201
    old = (await debt(s))['books'][0]['state']
    key = 'refund_due' if action == 'prior_refund' else 'remaining'
    assert old['balance'][key] == amount
    path = f'/api/v1/hr/employees/{s.eid}/lifecycle'
    try:
        leave = await s.a.post(path, json=dict(action='resign', effective_date='2026-11-30',
            last_pay_date='2026-11-30', reason='原任期结束'))
        assert leave.status_code == 200, leave.text
        returned = await s.a.post(path, json=dict(action='rehire', effective_date='2026-12-01', reason='新任期'))
        assert returned.status_code == 200, returned.text
        await confirm_rehire_salary(s, '600')
        pay = await initial_lock(s, '2026-12')
        assert pay.gross_pay == 2050 and pay.net_pay == 1450
        assert pay.annual_payroll_basis['sources'].get('recovery') is None
        reader = await fresh_admin(s, s.a)
        await assert_pay_lines(reader, pay, {'PRIOR': D(0), 'RECOVERY': D(0), 'REFUND': D(0), 'ANN': D(50)})
        before = await protected_rows(s)
        value = await debt(s)
        [archive] = value['books']
        assert archive['prior_period'] == '2026-11' and not archive['source_changed']
        assert archive['state'] == old and archive['recheck_basis'] is None and not value['candidates']
        target = f'{s.recovery_path}/{s.recovery_id}/events'
        payload = dict(expected_configuration_token=value['configuration_token'], request_key='old-term-payment',
                       action=action, amount=amount, effective_period='2026-12', reason='单独核对原任期收付',
                       reference='原任期工资外收付记录')
        assert (await s.a.post(target, json=payload)).status_code == 409
        payload.update(prior_period='2026-11')
        for invalid in [dict(amount='100'), dict(reference='已核对凭据:cash'), dict(prior_period='2026-10'),
                        dict(action='cancel', amount='0', reference='')]:
            assert (await s.a.post(target, json=payload | invalid)).status_code == 409
        restricted = await role_login(s, ['payroll:read'], VISIBLE)
        assert (await restricted.post(target, json=payload)).status_code == 403
        hidden = await role_login(s, ['payroll:read', 'payroll:adjust'], {})
        assert (await hidden.get(s.recovery_path, params={'year':2026})).json()['books'] == []
        assert (await hidden.post(target, json=payload)).status_code == 403
        assert (await reader.get(s.recovery_path, params={'year':2026})).json() == value
        saved = await s.a.post(target, json=payload)
        assert saved.status_code == 201, saved.text
        assert (await s.a.post(target, json=payload)).json()['idempotent']
        history = (await reader.get(s.recovery_path, params={'year':2026})).json()['books'][0]['state']
        assert history['status'] == 'settled' and history['balance'][key] == '0.00'
        assert history['events'][:-1] == old['events'] and history['events'][-1]['action'] == action
        if action == 'prior_refund':
            assert history['balance']['manual_refunded'] == '20.00' and history['balance']['payroll_refunded'] == '0.00'
        else:
            assert history['balance']['received'] == '70.00'
        assert await original_november(s) == s.original_november
        assert await protected_rows(s) == before
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))
