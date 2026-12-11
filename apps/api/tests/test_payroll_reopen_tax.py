"""用真实试算、锁定及台账核对逐人重开时的个税依据。"""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.models.attendance import PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee
from app.services.payroll_inputs import period_bounds
from app.services.payroll_month_start import employees_with_started_next_payroll_month
from app.services.payroll_reopen_tax import check_payroll_reopen_tax
from app.services.payroll_tax_settlement import BALANCES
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
@pytest.mark.parametrize('damage', ['missing_before', 'missing_balance', 'wrong_employee', 'wrong_month_tax', 'ledger_version', 'ledger_input'])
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
