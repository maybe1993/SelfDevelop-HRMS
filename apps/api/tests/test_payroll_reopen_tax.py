"""用真实试算、锁定及台账核对逐人重开时的个税依据。"""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.models.attendance import PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, SalaryItem, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee
from app.services.payroll_inputs import period_bounds
from app.services.payroll_month_start import employees_with_started_next_payroll_month
from app.services.payroll_reopen_tax import check_payroll_reopen_tax
from app.services.payroll_tax_settlement import BALANCES
from tests.test_absence_payroll_api import basis, expanded, final_lock, good, locks, sample, wage_closed
from tests.test_absence_payroll_api import configure as configure_absence
from tests.test_annual_payroll_api import annual_api
from tests.test_payroll_transactions import accounts, payroll_transactions


async def _lock(s, task_id):
    response = await s.a.post(f'/api/v1/payroll/tasks/{task_id}/lock', json={})
    assert response.status_code == 200, response.text
    async with s.factory() as db:
        return (await db.execute(select(PayrollDetail).where(PayrollDetail.task_id == task_id))).scalar_one()


async def _check(s, detail_id):
    async with s.factory() as db:
        result = await check_payroll_reopen_tax(db, detail_id)
        assert not db.new and not db.dirty and not db.deleted
        await db.commit()
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize('already_has_zero_ledger', [False, True])
async def test_matches_decimal_values_and_distinguishes_no_ledger_from_zero_ledger(
    payroll_transactions, already_has_zero_ledger,
):
    s = payroll_transactions
    async with s.factory() as db:
        profile = (await db.execute(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))).scalar_one()
        profile.monthly_salary = Decimal('100000.01')
        if already_has_zero_ledger:
            db.add(TaxLedger(
                employee_id=s.eid, tax_year=2026, version=7, months_paid=0,
                **{key: Decimal('0') for key in BALANCES},
            ))
        await db.commit()
    trial = await s.retrial(0)
    assert trial.status_code == 200, trial.text
    detail = await _lock(s, s.tids[0])
    result = await _check(s, detail.id)
    assert result.status == 'direct'
    assert detail.tax_snapshot['after']['cumulative_income'] == '100000.01'
    assert str(result.current_ledger.values['cumulative_income']) == '100000.0100'
    if already_has_zero_ledger:
        assert result.ledger_before.values == dict.fromkeys(BALANCES, Decimal('0'))
        assert result.ledger_before.months_paid == 0
        assert result.ledger_before.basis is None
        assert result.ledger_before.id == result.current_ledger.id
        assert (result.ledger_before.version, result.current_ledger.version) == (7, 8)
    else:
        assert result.ledger_before is None and result.current_ledger.version == 1
    async with s.factory() as db:
        after = await db.get(PayrollDetail, detail.id)
        ledger = await db.get(TaxLedger, result.current_ledger.id)
        assert (after.status, after.tax, after.tax_snapshot) == ('locked', detail.tax, detail.tax_snapshot)
        assert ledger.version == result.current_ledger.version
        assert ledger.tax_basis == result.current_ledger.basis
        assert {key: getattr(ledger, key) for key in BALANCES} == result.current_ledger.values


@pytest.mark.asyncio
@pytest.mark.parametrize('damage', [
    'missing_before', 'missing_balance', 'wrong_employee', 'wrong_month_tax',
    'wrong_input_version', 'wrong_policy_digest', 'ledger_version', 'ledger_input',
])
async def test_incomplete_or_inconsistent_tax_evidence_requires_manual_review(payroll_transactions, damage):
    s = payroll_transactions
    detail = await _lock(s, s.tids[0])
    async with s.factory() as db:
        row = await db.get(PayrollDetail, detail.id)
        snapshot = deepcopy(row.tax_snapshot)
        if damage == 'missing_before':
            snapshot.pop('ledger_before')
        elif damage == 'missing_balance':
            snapshot['after'].pop('cumulative_tax_free')
        elif damage == 'wrong_employee':
            snapshot['employee_id'] += 1
        elif damage == 'wrong_month_tax':
            snapshot['month_tax'] = '0'
        elif damage == 'wrong_input_version':
            snapshot['input_version'] += 1
        elif damage == 'wrong_policy_digest':
            snapshot['policy_digest'] = '0' * 64
        else:
            ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
            if damage == 'ledger_version':
                ledger.version += 1
            else:
                ledger.tax_basis = {**ledger.tax_basis, 'input_id': ledger.tax_basis['input_id'] + 1}
        row.tax_snapshot = snapshot
        await db.commit()
    assert (await _check(s, detail.id)).status == 'manual_review'


@pytest.mark.asyncio
@pytest.mark.parametrize('field', BALANCES)
async def test_matching_edited_snapshot_and_ledger_must_still_match_sealed_wages(payroll_transactions, field):
    s = payroll_transactions
    detail = await _lock(s, s.tids[0])
    assert (await _check(s, detail.id)).status == 'direct'
    async with s.factory() as db:
        row = await db.get(PayrollDetail, detail.id)
        ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
        snapshot = deepcopy(row.tax_snapshot)
        edited = Decimal(snapshot['after'][field]) + Decimal('1')
        snapshot['after'][field] = str(edited)
        row.tax_snapshot = snapshot
        setattr(ledger, field, edited)
        ledger_id = ledger.id
        await db.commit()

    assert (await _check(s, detail.id)).status == 'manual_review'
    async with s.factory() as db:
        row = await db.get(PayrollDetail, detail.id)
        ledger = await db.get(TaxLedger, ledger_id)
        assert row.status == 'locked' and Decimal(row.tax_snapshot['after'][field]) == getattr(ledger, field) == edited


async def _post_tax_version(s, policy_id, parameters, reason):
    saved = await s.a.post('/api/v1/payroll/tax/inputs', json=dict(
        employee_id=s.eid, period='2026-11', policy_id=policy_id, parameters=parameters, reason=reason,
    ))
    assert saved.status_code == 201, saved.text
    return saved.json()['id']


@pytest.mark.asyncio
async def test_tax_check_uses_original_input_version_with_nonzero_deductions(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        seeded_input = (await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))).scalar_one()
        original_parameters = deepcopy(seeded_input.parameters)
        policy_id = seeded_input.policy_id
        db.add(SalaryItem(
            scheme_id=s.schemes[0], code='FREE', name='隔离免税收入', formula='2000',
            item_type='income', taxable=False,
        ))
        await db.commit()
    original_parameters['special_additional']['children_education'] = '500'
    original_parameters['other_deduction'] = '70'
    original_id = await _post_tax_version(s, policy_id, original_parameters, '核对隔离员工本期计税')
    calculated = await s.retrial(0)
    assert calculated.status_code == 200, calculated.text
    detail = await _lock(s, s.tids[0])
    assert detail.tax_snapshot['input_id'] == original_id and detail.tax_snapshot['input_version'] == 2

    updated_parameters = deepcopy(original_parameters)
    updated_parameters['special_additional']['children_education'] = '800'
    assert await _post_tax_version(s, policy_id, updated_parameters, '另行登记更新后的个税资料') != original_id

    result = await _check(s, detail.id)
    assert result.status == 'direct'
    assert result.current_ledger.values == {
        'cumulative_income': Decimal('102000'),
        'cumulative_tax_free': Decimal('2000'),
        'cumulative_special_deduction': Decimal('600'),
        'cumulative_special_additional': Decimal('500'),
        'cumulative_other_deduction': Decimal('70'),
        'cumulative_tax_paid': Decimal('6863'),
    }
    async with s.factory() as db:
        archived_input = await db.get(PayrollTaxInput, original_id)
        changed = deepcopy(original_parameters)
        changed['other_deduction'] = '71'
        archived_input.parameters = changed
        await db.commit()
    assert (await _check(s, detail.id)).status == 'manual_review'


@pytest.mark.asyncio
async def test_sealed_absence_tax_uses_deduction_once(wage_closed):
    s = wage_closed
    await configure_absence(s, 'deduction')
    task_id = good(await s.calc())['task_id']
    good(await s.client.post(f'/api/v1/payroll/tasks/{task_id}/lock'))
    row = await s.db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task_id).execution_options(
        populate_existing=True,
    ))
    assert Decimal(row.tax_snapshot['absence_wage_adjustment']['amount']) == Decimal('1000')
    checked = await check_payroll_reopen_tax(s.db, row.id)
    assert checked.status == 'direct'
    assert checked.current_ledger.values['cumulative_income'] == Decimal('20750')
    assert checked.current_ledger.values['cumulative_tax_paid'] == Decimal('472.50')
    sealed = deepcopy(row.absence_payroll_basis)
    for field, damaged in [('fields', None), ('restored_fields', [])]:
        row.absence_payroll_basis = sealed | {field: damaged}
        await s.db.flush()
        checked = await check_payroll_reopen_tax(s.db, row.id)
        assert checked.status == 'manual_review'
    row.absence_payroll_basis = sealed
    await s.db.flush()


@pytest.mark.asyncio
async def test_original_annual_tax_adjustment_must_keep_valid_sealed_basis(annual_api):
    s = annual_api
    calculated = await s.retrial(0)
    assert calculated.status_code == 200, calculated.text
    detail = await _lock(s, calculated.json()['task_id'])
    assert Decimal(detail.tax_snapshot['annual_wage_adjustment']['amount']) == 0
    assert (await _check(s, detail.id)).status == 'direct'
    async with s.factory() as db:
        row = await db.get(PayrollDetail, detail.id)
        corrupted = deepcopy(row.annual_payroll_basis)
        corrupted['digest'] = '0' * 64
        row.annual_payroll_basis = corrupted
        await db.commit()
    assert (await _check(s, detail.id)).status == 'manual_review'


@pytest.mark.asyncio
async def test_same_month_other_locked_batch_prevents_direct_for_both_and_refreshes_cached_ledger(payroll_transactions):
    s = payroll_transactions
    first = await _lock(s, s.tids[0])
    assert (await _check(s, first.id)).status == 'direct'
    rechecked = await s.retrial(1)
    assert rechecked.status_code == 200, rechecked.text
    async with s.factory() as db:
        cached_ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
        assert cached_ledger.version == 1
        second = await _lock(s, s.tids[1])
        result = await check_payroll_reopen_tax(db, first.id)
        assert result.status == 'manual_review' and result.current_ledger.version == 2
    # 另一批就是现台账来源，也不能视作可单独反冲。
    assert (await _check(s, second.id)).status == 'manual_review'


@pytest.mark.asyncio
async def test_tax_check_holds_the_payroll_employee_lock_until_transaction_ends(payroll_transactions):
    s = payroll_transactions
    detail = await _lock(s, s.tids[0])
    same_employee_lock = select(Employee.id).where(Employee.id == s.eid).with_for_update(
        key_share=True, nowait=True,
    )
    async with s.factory() as db, s.factory() as independent:
        assert (await check_payroll_reopen_tax(db, detail.id)).status == 'direct'
        with pytest.raises(DBAPIError) as blocked:
            await independent.execute(same_employee_lock)
        assert blocked.value.orig.sqlstate == '55P03'
        await independent.rollback()
        await db.commit()
        assert await independent.scalar(same_employee_lock) == s.eid


async def _trial_period(s, period):
    start, end = period_bounds(period)
    async with s.factory() as db:
        shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id == s.eid).limit(1))
        source = (await db.execute(select(PayrollTaxInput).where(
            PayrollTaxInput.employee_id == s.eid, PayrollTaxInput.period == '2026-11',
        ))).scalar_one()
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            db.add(ShiftSchedule(employee_id=s.eid, work_date=day, shift_id=shift_id))
            db.add_all([
                PunchRecord(employee_id=s.eid, work_date=day, punch_type=side, punch_minute=minute,
                            source_system='csv', external_id=f'reopen-tax-{s.eid}-{day}-{side}',
                            content_hash='a' * 64)
                for side, minute in [('punch_in', 540), ('punch_out', 1080)]
            ])
        await db.commit()
    attendance = await s.a.post('/api/v1/attendance/calculate', json=dict(
        start_date=start.isoformat(), end_date=end.isoformat(), employee_ids=[s.eid],
    ))
    assert attendance.status_code == 200, attendance.text
    saved = await s.a.post('/api/v1/payroll/tax/inputs', json=dict(
        employee_id=s.eid, period=period, policy_id=source.policy_id,
        parameters=source.parameters, reason='逐人重开测试核对当月个税资料',
    ))
    assert saved.status_code == 201, saved.text
    trial = await s.a.post('/api/v1/payroll/calculate', json=dict(
        period=period, scheme_id=s.schemes[0], employee_ids=[s.eid],
    ))
    assert trial.status_code == 200, trial.text
    return trial.json()['task_id']


@pytest.mark.asyncio
async def test_gap_followed_by_same_year_locked_payroll_requires_replay_and_other_year_is_independent(payroll_transactions):
    s = payroll_transactions
    november = await _lock(s, s.tids[0])
    async with s.factory() as db:
        db.add(TaxLedger(
            employee_id=s.eid, tax_year=2027, version=7, months_paid=0,
            **{key: Decimal('0') for key in BALANCES},
        ))
        await db.commit()
    january = await _lock(s, await _trial_period(s, '2027-01'))
    march_task_id = await _trial_period(s, '2027-03')
    assert (await _check(s, january.id)).status == 'direct'
    march = await _lock(s, march_task_id)

    async with s.factory() as db:
        assert await employees_with_started_next_payroll_month(db, '2027-01', [s.eid]) == set()
    result = await _check(s, january.id)
    assert result.status == 'replay_required'
    assert result.ledger_before.id == result.current_ledger.id
    assert result.ledger_before.version == 7
    assert result.current_ledger.basis == {
        'version': 1, 'period': '2027-03', 'input_id': march.tax_snapshot['input_id'],
    }
    assert result.current_ledger.version == 9
    assert result.current_ledger.values == {key: Decimal(march.tax_snapshot['after'][key]) for key in BALANCES}
    assert (await _check(s, november.id)).status == 'direct'

    async with s.factory() as db:
        row = await db.get(PayrollDetail, january.id)
        snapshot = deepcopy(row.tax_snapshot)
        snapshot['ledger_before']['id'] += 1
        row.tax_snapshot = snapshot
        await db.commit()
    assert (await _check(s, january.id)).status == 'manual_review'

    async with s.factory() as db:
        original = await db.get(PayrollDetail, january.id)
        original.tax_snapshot = january.tax_snapshot
        successor = await db.get(PayrollDetail, march.id)
        ledger = await db.get(TaxLedger, result.current_ledger.id)
        snapshot = deepcopy(successor.tax_snapshot)
        ledger.cumulative_income += Decimal('1')
        snapshot['after']['cumulative_income'] = str(ledger.cumulative_income)
        successor.tax_snapshot = snapshot
        await db.commit()
    assert (await _check(s, january.id)).status == 'manual_review'


@pytest.mark.asyncio
async def test_inconsistent_intermediate_locked_month_cannot_pass_tax_replay_check(payroll_transactions):
    sample = payroll_transactions
    january = await _lock(sample, await _trial_period(sample, '2027-01'))
    march = await _lock(sample, await _trial_period(sample, '2027-03'))
    april = await _lock(sample, await _trial_period(sample, '2027-04'))
    before = await _check(sample, january.id)
    assert before.status == 'replay_required'
    assert before.current_ledger.basis['period'] == '2027-04'
    assert before.current_ledger.values == {key: Decimal(april.tax_snapshot['after'][key]) for key in BALANCES}

    # Alter disjoint parts of the middle month's evidence. Its wages and the latest month's snapshots still agree.
    for section, key, value in (
        (('ledger_before', 'basis'), 'input_id', march.tax_snapshot['ledger_before']['basis']['input_id'] + 1),
        (('ledger_before', 'basis'), 'version', True),
        (('explanation',), 'tax_rate', '0.7777'),
    ):
        async with sample.factory.begin() as db:
            stored = await db.get(PayrollDetail, march.id)
            damaged = deepcopy(march.tax_snapshot)
            field = damaged
            for part in section:
                field = field[part]
            field[key] = value
            stored.tax_snapshot = damaged
        refused = await _check(sample, january.id)
        assert refused.status == 'manual_review'
        assert refused.current_ledger == before.current_ledger
    async with sample.factory() as db:
        reread = await db.get(PayrollDetail, april.id)
        assert reread.tax_snapshot == april.tax_snapshot and reread.tax == april.tax and reread.status == 'locked'
