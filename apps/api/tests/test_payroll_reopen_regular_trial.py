"""用隔离服务器已锁工资验证普通修订的公式项目、个税、实发差额和原账保护。"""
from copy import deepcopy
from decimal import Decimal

import pytest
from sqlalchemy import delete, inspect, select

from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, TaxLedger
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.services.payroll_calc import SalaryItem
from app.services.payroll_reopen_regular_trial import RegularTrialError, trial_regular_payroll_reopen
from tests.rbac_client import patch_role
from tests.test_absence_payroll_api import basis, expanded, final_lock, good, locks, sample, wage_closed
from tests.test_absence_payroll_api import configure as configure_absence
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_requests import VISIBLE, read_reopen_state
from tests.test_payroll_reopen_tax import _lock, _trial_period
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions


def basic_sources(original):
    return dict(original_detail_id=original.id, employee_id=original.employee_id, period=original.period,
        items=[SalaryItem('BASE', '基本工资', 'base_salary'),
               SalaryItem('SIHF', '个人社保公积金', 'si_employee + hf_employee', item_type='deduction')],
        fields={'base_salary': Decimal('110000'), 'si_employee': Decimal('300'), 'hf_employee': Decimal('100')},
        attendance_snapshot=deepcopy(original.attendance_snapshot), restored_fields=None, annual_context=None)


async def _read_reopen_trial_state(sample, acting_client, base, saved_url, employee_id):
    reader, revision_and_wages = await read_reopen_state(sample, acting_client, base, {'employee_ids': [employee_id]})
    draft = await reader.get(saved_url, params={'employee_id': employee_id})
    assert draft.status_code == 200, draft.text
    return revision_and_wages, draft.json()


@pytest.mark.asyncio
async def test_actual_regular_formulas_make_revised_items_tax_and_net_but_do_not_save(payroll_transactions):
    s = payroll_transactions
    original = await _lock(s, s.tids[0])
    protected = await protected_rows(s)
    async with s.factory.begin() as db:
        result = await trial_regular_payroll_reopen(db, **basic_sources(original))
        assert not db.new and not db.dirty and not db.deleted and inspect(result.draft).transient

    # 本合成档次累计减除 5000 元、税率 10%、速算扣除 2520 元。
    old_contribution = original.si_employee + original.hf_employee
    old_tax = (Decimal('100000') - old_contribution - 5000) * Decimal('.1') - 2520
    assert original.gross_pay == 100000 and original.tax == old_tax
    assert result.original_net_pay == 100000 - old_contribution - old_tax
    assert result.draft.original_detail_id == original.id and result.draft.status == 'draft'
    assert result.summary.gross_pay == result.summary.taxable_income == 110000
    assert {item.code: (item.amount, item.item_type) for item in result.summary.items} == {
        'BASE': (110000, 'income'), 'SIHF': (400, 'deduction'),
    }
    assert result.summary.tax == result.draft.tax == 7940
    assert result.summary.net_pay == result.draft.net_pay == 101660
    assert result.net_difference == Decimal('101660') - (100000 - old_contribution - old_tax)
    assert result.draft.tax_snapshot['after']['cumulative_income'] == '110000'
    assert result.draft.tax_snapshot['explanation']['month_tax'] == '7940'
    assert result.tax_projection.months[0].difference == 7940 - old_tax
    assert result.calculation_basis['fields']['base_salary'] == '110000'
    smaller = basic_sources(original)
    smaller['fields']['base_salary'] = Decimal('90000')
    async with s.factory.begin() as db:
        lower = await trial_regular_payroll_reopen(db, **smaller)
    assert lower.summary.tax == 5940 and lower.summary.net_pay == 83660
    assert lower.net_difference == Decimal('83660') - result.original_net_pay < 0
    assert await protected_rows(s) == protected


@pytest.mark.asyncio
async def test_reject_other_employee_wrong_period_and_unproven_annual_inputs(payroll_transactions):
    s = payroll_transactions
    original = await _lock(s, s.tids[0])
    protected = await protected_rows(s)
    sources = basic_sources(original)
    for replacement in (
        {'employee_id': original.employee_id + 1}, {'period': '2026-12'}, {'annual_context': {}},
        {'fields': sources['fields'] | {'annual_recovery_refund': Decimal('50')}},
        {'attendance_snapshot': {}},
    ):
        async with s.factory.begin() as db:
            with pytest.raises(RegularTrialError) as error:
                await trial_regular_payroll_reopen(db, **(sources | replacement))
            assert error.value.status == 'manual_review'
            assert not db.new and not db.dirty and not db.deleted
    assert await protected_rows(s) == protected


@pytest.mark.asyncio
@pytest.mark.parametrize('sample', ['no_history', 'unverified_history'], indirect=True)
async def test_replay_confirmed_absence_deduction_exactly_once(wage_closed, sample):
    s = wage_closed
    await configure_absence(s, 'deduction')
    task_id = good(await s.calc())['task_id']
    good(await s.client.post(f'/api/v1/payroll/tasks/{task_id}/lock'))
    row = await s.db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task_id)
                            .execution_options(populate_existing=True))
    proof = row.absence_payroll_basis
    original = deepcopy({col.key: getattr(row, col.key) for col in row.__table__.columns})
    ledger_query = select(TaxLedger.__table__).where(TaxLedger.employee_id == s.eid)
    ledger_before = (await s.db.execute(ledger_query)).all()
    assert ledger_before
    arguments = dict(original_detail_id=row.id, employee_id=s.eid, period=row.period,
        items=[SalaryItem(**item) for item in proof['items']],
        fields={key: Decimal(value) for key, value in proof['fields'].items()},
        restored_fields={key: Decimal(value) for key, value in proof['restored_fields'].items()},
        attendance_snapshot=row.attendance_snapshot, annual_context=None)
    with pytest.raises(RegularTrialError):
        await trial_regular_payroll_reopen(s.db, **(arguments | {'restored_fields': None}))
    if sample.details:
        # 有同年旧工资却没有当时的个税依据时，不得忽略旧账继续重算。
        assert any(d.employee_id == s.eid and not d.tax_snapshot for d in sample.details)
        with pytest.raises(RegularTrialError) as error:
            await trial_regular_payroll_reopen(s.db, **arguments)
        assert error.value.status == 'manual_review'
        await s.db.refresh(row)
        assert {col.key: getattr(row, col.key) for col in row.__table__.columns} == original
        assert (await s.db.execute(ledger_query)).all() == ledger_before
        return
    result = await trial_regular_payroll_reopen(s.db, **arguments)
    assert result.draft.absence_payroll_basis == proof
    assert result.draft.tax_snapshot == row.tax_snapshot
    assert result.summary.gross_pay == Decimal('21750')
    assert result.summary.taxable_income == Decimal('20750') and result.summary.tax == Decimal('472.50')
    assert result.summary.net_pay == Decimal('20277.50') and result.net_difference == 0
    assert inspect(result.draft).transient and not s.db.new and not s.db.dirty
    await s.db.commit()
    await s.db.refresh(row)
    assert {col.key: getattr(row, col.key) for col in row.__table__.columns} == original
    assert (await s.db.execute(ledger_query)).all() == ledger_before


@pytest.mark.asyncio
async def test_reopen_trial_endpoint_reads_current_salary_and_leaves_original_payroll_unchanged(payroll_transactions):
    s = payroll_transactions
    original = await _lock(s, s.tids[0])
    base = f'/api/v1/payroll/tasks/{s.tids[0]}/reopen/revisions'
    selected = {'employee_id': s.eid}
    try:
        registered = await s.a.post(base, json={**selected, 'request_key': 'regular-revision', 'reason': '核对月薪标准'})
        assert registered.status_code == 201, registered.text
        revision_id = registered.json()['id']
        async with s.factory.begin() as db:
            salary = await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))
            salary.monthly_salary = Decimal('110000')

        protected = await protected_rows(s)
        trial_url = f'{base}/{revision_id}/trial'
        assert (await s.a.post(trial_url, json={**selected, 'gross_pay': '1'})).status_code == 422
        assert (await s.a.post(trial_url, json={'employee_id': s.eid + 1})).status_code == 404
        visible = {'payroll:view_amount': {'payroll': 'visible'}}
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
        clerk = await role_login(s, ['payroll:read', 'payroll:reopen'], visible)
        assert (await clerk.post(trial_url, json=selected)).status_code == 403
        grants = ['payroll:read', 'payroll:reopen', 'payroll:calculate']
        hidden = await role_login(s, grants, {})
        assert (await hidden.post(trial_url, json=selected)).status_code == 403
        trial_user = await role_login(s, grants, visible)
        assert (await trial_user.get('/api/v1/auth/me')).json()['is_super'] is False
        response = await trial_user.post(trial_url, json=selected)
        assert response.status_code == 200, response.text
        result = response.json()
        assert (result['status'], result['revision_id'], result['employee_id'], result['period']) == (
            'trial_review', revision_id, s.eid, '2026-11',
        )
        assert result['original_detail_id'] == original.id
        assert Decimal(result['original']['net_pay']) == original.net_pay
        assert Decimal(result['proposed']['gross_pay']) == 110000
        assert Decimal(result['proposed']['tax']) == original.tax + 1000
        assert Decimal(result['net_difference']) == 9000
        assert result['later_tax_review_required'] is False
        assert dict((item['name'], Decimal(item['amount'])) for item in result['items']) == {
            '核对应发工资': Decimal('110000'), '个人社保公积金': Decimal('600'),
        }
        again = await s.b.post(trial_url, json=selected)
        assert result['original_evidence']['bank_export_count'] is None
        assert again.status_code == 200 and again.json() == {
            **result, 'original_evidence': {**result['original_evidence'], 'bank_export_count': 0},
        }
        assert await protected_rows(s) == protected
        assert (await s.retrial(0)).status_code == 404

        reopened = await s.a.post(f'{base}/{revision_id}/cancel', json={**selected, 'reason': '本次只核对差额'})
        assert reopened.status_code == 200 and reopened.json()['status'] == 'cancelled'
        assert (await s.b.post(trial_url, json=selected)).status_code == 404
        assert await protected_rows(s) == protected
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.original_detail_id == original.id))


@pytest.mark.asyncio
async def test_trial_reports_later_locked_month_even_if_amounts_match(payroll_transactions):
    s = payroll_transactions
    january_task = await _trial_period(s, '2027-01')
    january = await _lock(s, january_task)
    await _lock(s, await _trial_period(s, '2027-03'))
    base = f'/api/v1/payroll/tasks/{january_task}/reopen/revisions'
    selected = {'employee_id': s.eid}
    try:
        registered = await s.a.post(base, json={**selected, 'request_key': 'later-month', 'reason': '核对后续个税'})
        assert registered.status_code == 201, registered.text
        response = await s.b.post(f'{base}/{registered.json()["id"]}/trial', json=selected)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['later_tax_review_required'] is True
        assert Decimal(result['net_difference']) == 0
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.original_detail_id == january.id))


@pytest.mark.asyncio
async def test_save_trial_rechecks_current_salary_and_retains_review_history(payroll_transactions):
    s = payroll_transactions
    original = await _lock(s, s.tids[0])
    reviewer = await role_login(s, ['payroll:read', 'payroll:reopen', 'payroll:calculate'],
                                {'payroll:view_amount': {'payroll': 'visible'}})
    assert (await reviewer.get('/api/v1/auth/me')).json()['user_id'] == s.uid != s.aid
    base = f'/api/v1/payroll/tasks/{s.tids[0]}/reopen/revisions'
    selected = {'employee_id': s.eid}
    try:
        request = await s.a.post(base, json={**selected, 'request_key': 'draft-review', 'reason': '核对新版工资'})
        assert request.status_code == 201, request.text
        revision_id = request.json()['id']
        preview_url = f'{base}/{revision_id}/trial'
        save_url, saved_url = preview_url + '/save', preview_url + '/saved'
        old = await s.a.post(preview_url, json=selected)
        assert old.status_code == 200 and old.json()['saved_trial'] is None
        old_ref = old.json()['calculation_ref']
        absent = await s.b.get(saved_url, params=selected)
        assert absent.status_code == 200 and absent.json() is None
        original_rows = await protected_rows(s)

        saved_versions = []
        for attempt, salary_amount in enumerate(('110000', '115000', '110000'), 1):
            async with s.factory.begin() as db:
                profile = await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))
                profile.monthly_salary = Decimal(salary_amount)
            if attempt == 1:
                stale = await s.b.post(save_url, json={**selected, 'calculation_ref': old_ref, 'request_key': 'stale'})
                assert stale.status_code == 409 and stale.json()['code'] == 'PAYROLL_REOPEN_TRIAL_CHANGED'
                assert (await s.b.get(saved_url, params=selected)).json() is None
            preview = await s.a.post(preview_url, json=selected)
            assert preview.status_code == 200, preview.text
            version = preview.json()
            assert Decimal(version['proposed']['gross_pay']) == Decimal(salary_amount)
            submitted = {**selected, 'calculation_ref': version['calculation_ref'], 'request_key': f'save-{attempt}'}
            saved = await s.a.post(save_url, json=submitted)
            assert saved.status_code == 201, saved.text
            record = saved.json()
            assert record['saved_trial']['id'] and record['saved_trial']['operator']
            assert record['calculation_ref'] == version['calculation_ref'] and record['proposed'] == version['proposed']
            retry = await s.a.post(save_url, json=submitted)
            assert retry.status_code == 201 and retry.json() == record
            readback = await s.b.get(saved_url, params=selected)
            assert readback.status_code == 200 and readback.json() == record
            saved_versions.append(record)
            assert await protected_rows(s) == original_rows

        first, second, third = saved_versions
        assert first['calculation_ref'] == third['calculation_ref'] != second['calculation_ref']
        assert first['saved_trial']['id'] < second['saved_trial']['id'] < third['saved_trial']['id']
        first_receipt = {**selected, 'request_key': 'save-1'}
        previous = await s.a.get(saved_url, params=first_receipt)
        assert previous.status_code == 200 and previous.json() == first
        unrelated_receipt = await reviewer.get(saved_url, params=first_receipt)
        assert unrelated_receipt.status_code == 200 and unrelated_receipt.json() is None
        key_changed = await s.a.post(save_url, json={**first_receipt, 'calculation_ref': second['calculation_ref']})
        assert key_changed.status_code == 409 and key_changed.json()['code'] == 'PAYROLL_REOPEN_TRIAL_REQUEST_CHANGED'
        previous_retry = await s.a.post(save_url, json={**first_receipt, 'calculation_ref': first['calculation_ref']})
        assert previous_retry.status_code == 201 and previous_retry.json() == first
        assert (await s.b.get(saved_url, params=selected)).json() == third

        cancelled = await s.a.post(f'{base}/{revision_id}/cancel', json={**selected, 'reason': '取消后保留草稿历史'})
        assert cancelled.status_code == 200
        assert (await s.b.get(saved_url, params=selected)).status_code == 404
        async with s.factory() as db:
            history = (await db.scalars(select(PayrollReopenTrial).where(
                PayrollReopenTrial.revision_id == revision_id).order_by(PayrollReopenTrial.id))).all()
            assert [Decimal(row.snapshot['summary']['proposed']['gross_pay']) for row in history] == [110000, 115000, 110000]
            assert all(row.actor_user_id == s.aid for row in history)
        assert await protected_rows(s) == original_rows
    finally:
        async with s.factory.begin() as db:
            revision_rows = select(PayrollReopenRevision.id).where(PayrollReopenRevision.original_detail_id == original.id)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revision_rows)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.original_detail_id == original.id))


@pytest.mark.asyncio
@pytest.mark.parametrize('missing_permission', ['payroll:reopen', 'payroll:read', 'payroll:calculate', 'payroll:view_amount'])
async def test_reopen_trial_and_saved_draft_keep_original_state_after_permission_change(
    payroll_transactions, missing_permission,
):
    sample = payroll_transactions
    original = await _lock(sample, sample.tids[0])
    base = f'/api/v1/payroll/tasks/{original.task_id}/reopen'
    selected = {'employee_id': original.employee_id}
    grants = ['payroll:read', 'payroll:reopen', 'payroll:calculate']
    try:
        clerk = await role_login(sample, grants, VISIBLE)
        registered = await clerk.post(base + '/revisions', json={
            **selected, 'request_key': 'trial-before-permission-change', 'reason': '核对月薪标准',
        })
        assert registered.status_code == 201, registered.text
        trial_url = f'{base}/revisions/{registered.json()["id"]}/trial'
        save_url, saved_url = trial_url + '/save', trial_url + '/saved'
        trial = await clerk.post(trial_url, json=selected)
        assert trial.status_code == 200, trial.text
        save_request = {**selected, 'calculation_ref': trial.json()['calculation_ref'], 'request_key': 'authorized-draft'}
        saved = await clerk.post(save_url, json=save_request)
        assert saved.status_code == 201, saved.text
        receipt_params = {**selected, 'request_key': save_request['request_key']}
        authorized = await clerk.get(saved_url, params=receipt_params)
        assert authorized.status_code == 200 and authorized.json() == saved.json()
        before = await _read_reopen_trial_state(sample, clerk, base, saved_url, original.employee_id)
        assert before[1]['saved_trial']['id'] == saved.json()['saved_trial']['id']
        original_rows = await protected_rows(sample)

        restricted = await role_login(sample, [code for code in grants if code != missing_permission],
                                      {} if missing_permission == 'payroll:view_amount' else VISIBLE)
        requests = (
            ('POST', trial_url, {'json': selected}),
            ('POST', save_url, {'json': save_request | {'request_key': 'denied-draft'}}),
            ('GET', saved_url, {'params': selected}),
            ('GET', saved_url, {'params': receipt_params}),
        )
        for client, status, permission in ((clerk, 401, None), (restricted, 403, missing_permission)):
            for method, url, params in requests:
                denied = await client.request(method, url, **params)
                assert denied.status_code == status, denied.text
                assert denied.json().get('permission') == permission
                recovered = await _read_reopen_trial_state(sample, client, base, saved_url, original.employee_id)
                assert recovered == before
        assert await protected_rows(sample) == original_rows
    finally:
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).where(PayrollReopenRevision.original_detail_id == original.id)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.original_detail_id == original.id))


@pytest.mark.asyncio
async def test_trial_snapshot_keeps_original_issue_and_adjustment_outside_calculation(payroll_transactions):
    s = payroll_transactions
    original = await _lock(s, s.tids[0])
    base = f'/api/v1/payroll/tasks/{s.tids[0]}/reopen/revisions'
    selected = {'employee_id': s.eid}
    try:
        registered = await s.a.post(base, json={**selected, 'request_key': 'original-records', 'reason': '核对工资依据'})
        assert registered.status_code == 201, registered.text
        revision_id = registered.json()['id']
        preview_url = f'{base}/{revision_id}/trial'
        first = await s.a.post(preview_url, json=selected)
        assert first.status_code == 200, first.text
        first_ref = first.json()['calculation_ref']

        detail_url = f'/api/v1/payroll/details/{original.id}'
        issued = await s.a.post(detail_url + '/payslip')
        assert issued.status_code == 201, issued.text
        adjustment = await s.a.post(detail_url + '/adjustments', json={
            'adjust_type': 'supplement', 'amount': '125.50', 'reason': '原工资的合成调整',
        })
        assert adjustment.status_code == 201, adjustment.text
        after_original_operations = await protected_rows(s)
        stale = await s.a.post(preview_url + '/save', json={**selected,
            'calculation_ref': first_ref, 'request_key': 'stale-after-adjustment'})
        assert stale.status_code == 409 and stale.json()['code'] == 'PAYROLL_REOPEN_TRIAL_CHANGED'
        assert (await s.b.get(preview_url + '/saved', params=selected)).json() is None

        revised = await s.a.post(preview_url, json=selected)
        assert revised.status_code == 200, revised.text
        view = revised.json()
        assert view['calculation_ref'] != first_ref and 'original_records' not in view
        assert view['original_evidence'] == dict(adjustment_count=1, payslip_issued=True,
            payslip_acknowledged=False, bank_export_count=0, payment_status='unconfirmed')
        assert Decimal(view['net_difference']) == 0
        assert Decimal(view['original']['net_pay']) == Decimal(view['proposed']['net_pay']) == original.net_pay
        saved = await s.a.post(preview_url + '/save', json={**selected,
            'calculation_ref': view['calculation_ref'], 'request_key': 'checked-after-adjustment'})
        assert saved.status_code == 201, saved.text
        async with s.factory() as db:
            snapshot = (await db.get(PayrollReopenTrial, saved.json()['saved_trial']['id'])).snapshot
        records = snapshot['original_records']
        assert snapshot['insurance_basis'] == original.insurance_basis
        assert snapshot['attendance_period_basis'] == original.attendance_period_basis
        assert snapshot['salary_rate_basis'] == original.salary_rate_basis
        assert [row['id'] for row in records['payslip_issues']] == [issued.json()['payslip_id']]
        [before] = records['adjustments']
        assert (before['id'], Decimal(before['amount'])) == (adjustment.json()['id'], Decimal('125.50'))
        assert records['bank_export_lines'] == [] and records['payment_confirmation'] is None
        assert (await s.b.get(preview_url + '/saved', params=selected)).json() == saved.json()
        reader = await role_login(s, ['payroll:read', 'payroll:reopen', 'payroll:calculate'],
                                  {'payroll:view_amount': {'payroll': 'visible'}})
        independently_read = await reader.get(preview_url + '/saved', params=selected)
        assert independently_read.status_code == 200, independently_read.text
        assert independently_read.json()['original_evidence'] == {**view['original_evidence'], 'bank_export_count': None}
        assert await protected_rows(s) == after_original_operations
    finally:
        async with s.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).where(PayrollReopenRevision.original_detail_id == original.id)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.original_detail_id == original.id))
