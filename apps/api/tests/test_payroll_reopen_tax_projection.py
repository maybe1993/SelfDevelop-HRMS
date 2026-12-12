"""在服务器用真实工资与独立数据库连接验证内存个税重放。"""
from copy import deepcopy
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.services.payroll_reopen_tax_projection import PayrollTaxProjectionError, project_payroll_reopen_tax
from app.services.payroll_tax_settlement import BALANCES, digest
from tests.test_payroll_transactions import accounts, payroll_transactions
from tests.test_payroll_reopen_tax import _lock, _trial_period


def draft_from(original, wages):
    """金额和工资依据取自试算明细，身份绑定本次获准修订的原单。"""
    return PayrollDetail(original_detail_id=original.id, task_id=original.task_id, status='draft',
        employee_id=wages.employee_id, period=wages.period, gross_pay=wages.gross_pay,
        taxable_income=wages.taxable_income, si_employee=wages.si_employee, hf_employee=wages.hf_employee,
        attendance_snapshot=deepcopy(wages.attendance_snapshot),
        absence_payroll_basis=deepcopy(wages.absence_payroll_basis),
        annual_payroll_basis=deepcopy(wages.annual_payroll_basis), tax=wages.tax,
        tax_snapshot=deepcopy(wages.tax_snapshot))


async def protected_rows(sample):
    async with sample.factory() as db:
        queries = (
            select(PayrollTask.__table__).where(PayrollTask.scheme_id.in_(sample.schemes)).order_by(PayrollTask.id),
            select(PayrollDetail.__table__).where(PayrollDetail.employee_id == sample.eid).order_by(PayrollDetail.id),
            select(PayrollDetailItem.__table__).join(PayrollDetail).where(
                PayrollDetail.employee_id == sample.eid).order_by(PayrollDetailItem.id),
            select(TaxLedger.__table__).where(TaxLedger.employee_id == sample.eid).order_by(TaxLedger.id),
        )
        return [(await db.execute(query)).all() for query in queries]


async def project(sample, original, draft):
    async with sample.factory.begin() as db:
        result = await project_payroll_reopen_tax(db, original.id, draft)
        assert not db.new and not db.dirty and not db.deleted
        return result


@pytest.mark.asyncio
async def test_direct_projection_matches_independent_salary_trial_and_ignores_newer_tax_inputs(payroll_transactions):
    sample = payroll_transactions
    original = await _lock(sample, sample.tids[0])
    async with sample.factory() as db:
        wages = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == sample.tids[1]))
        source = await db.get(PayrollTaxInput, original.tax_snapshot['input_id'])
        parameters = deepcopy(source.parameters)
        parameters['other_deduction'] = '5432'
        db.add(PayrollTaxInput(employee_id=source.employee_id, period=source.period,
            policy_id=source.policy_id, version=source.version + 1, parameters=parameters,
            reason='新版本资料不应替代原工资采用版本', created_by=sample.aid))
        await db.commit()
    before = await protected_rows(sample)
    draft = draft_from(original, wages)
    saved_snapshot = deepcopy(draft.tax_snapshot)
    draft.tax = Decimal('0')  # 投影自行按新工资计算，不能沿用草稿中的税额。
    result = await project(sample, original, draft)
    [month] = result.months
    assert month.original_detail_id == original.id and month.period == original.period
    assert month.original_tax == original.tax and month.projected_tax == wages.tax
    assert month.difference == wages.tax - original.tax != 0
    assert result.final_balances == {key: Decimal(wages.tax_snapshot['after'][key]) for key in BALANCES}
    assert month.original_tax_ref == digest(original.tax_snapshot)
    assert month.original_after == result.current_ledger.values
    assert month.original_opening == month.projected_opening
    assert month.projected_after == result.final_balances
    assert draft.tax == 0 and draft.tax_snapshot == saved_snapshot
    assert await protected_rows(sample) == before


@pytest.mark.asyncio
async def test_projection_replays_only_actual_months_and_carries_revised_tax_across_gap(payroll_transactions):
    sample = payroll_transactions
    january = await _lock(sample, await _trial_period(sample, '2027-01'))
    march = await _lock(sample, await _trial_period(sample, '2027-03'))
    april = await _lock(sample, await _trial_period(sample, '2027-04'))
    before = await protected_rows(sample)
    draft = draft_from(january, january)
    # 将一月调整为 1000 元应发、900 元应税，社保 30 元、公积金 20 元。
    draft.gross_pay, draft.taxable_income = Decimal('1000'), Decimal('900')
    draft.si_employee, draft.hf_employee = Decimal('30'), Decimal('20')
    result = await project(sample, january, draft)
    assert [row.original_detail_id for row in result.months] == [january.id, march.id, april.id]
    assert [row.period for row in result.months] == ['2027-01', '2027-03', '2027-04']
    assert [row.original_tax for row in result.months] == [january.tax, march.tax, april.tax]
    # 合成政策按每月 5000 元减除，累计 36,000 / 144,000 为相邻税档边界。
    taxable = Decimal('900') - Decimal('50')
    paid = Decimal('0')
    expected_taxes = [paid]
    for detail, months, rate, quick in ((march, 3, Decimal('0.10'), 2520),
                                        (april, 4, Decimal('0.20'), 16920)):
        taxable += detail.taxable_income - detail.si_employee - detail.hf_employee
        base = taxable - 5000 * months
        assert (36000 < base <= 144000 if months == 3 else 144000 < base <= 300000)
        due = (base * rate - quick).quantize(Decimal('0.01'))
        expected_taxes.append(due - paid)
        paid = due
    assert [row.projected_tax for row in result.months] == expected_taxes
    assert result.months[1].difference != 0
    assert result.final_balances['cumulative_tax_paid'] == paid
    expected = {key: Decimal(april.tax_snapshot['after'][key]) for key in BALANCES}
    expected['cumulative_income'] += draft.gross_pay - january.gross_pay
    expected['cumulative_tax_free'] += (draft.gross_pay - draft.taxable_income
                                         - (january.gross_pay - january.taxable_income))
    expected['cumulative_special_deduction'] += (draft.si_employee + draft.hf_employee
                                                  - january.si_employee - january.hf_employee)
    expected['cumulative_tax_paid'] = paid
    assert result.final_balances == expected and await protected_rows(sample) == before
    assert result.current_ledger.months_paid == 4 and result.current_ledger.version == 3
    assert result.current_ledger.values == result.months[-1].original_after
    assert [row['period'] for row in result.sealed_year_entries] == ['2027-01', '2027-03', '2027-04']
    assert [row['effective_detail_id'] for row in result.sealed_year_entries] == [january.id, march.id, april.id]
    assert [row.original_tax_ref for row in result.months] == [
        digest(detail.tax_snapshot) for detail in (january, march, april)
    ]
    assert [row.projected_opening for row in result.months[1:]] == [
        row.projected_after for row in result.months[:-1]
    ]
    assert result.months[-1].projected_after == result.final_balances
    untouched = await project(sample, march, draft_from(march, march))
    assert [row.period for row in untouched.months] == ['2027-03', '2027-04']
    assert untouched.sealed_year_entries == result.sealed_year_entries

    async with sample.factory.begin() as db:
        row = await db.get(PayrollDetail, march.id)
        damaged = deepcopy(row.tax_snapshot)
        damaged['explanation']['month_tax'] = '-1'
        row.tax_snapshot = damaged
    damaged_state = await protected_rows(sample)
    with pytest.raises(PayrollTaxProjectionError) as error:
        await project(sample, january, draft)
    assert error.value.status == 'manual_review'
    assert await protected_rows(sample) == damaged_state


@pytest.mark.asyncio
async def test_projection_refuses_wrong_binding_unsealed_original_and_missing_deduction_evidence(payroll_transactions):
    sample = payroll_transactions
    original = await _lock(sample, sample.tids[0])
    async with sample.factory() as db:
        unlocked = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == sample.tids[1]))
    before = await protected_rows(sample)
    for field, value in (
        ('original_detail_id', unlocked.id), ('employee_id', original.employee_id + 1),
        ('task_id', unlocked.task_id), ('period', '2026-12'), ('status', 'locked'),
        ('si_employee', Decimal('-10')), ('taxable_income', original.gross_pay + 1),
        ('attendance_snapshot', {'closing_attendance': {'absent_minutes': 60}}),
        ('annual_payroll_basis', {}), ('absence_payroll_basis', {}),
        ('tax_snapshot', {**original.tax_snapshot, 'employee_id': original.employee_id + 1}),
    ):
        draft = draft_from(original, original)
        setattr(draft, field, value)
        with pytest.raises(PayrollTaxProjectionError) as error:
            await project(sample, original, draft)
        assert error.value.status == 'manual_review'
    with pytest.raises(PayrollTaxProjectionError):
        await project(sample, unlocked, draft_from(unlocked, unlocked))
    assert await protected_rows(sample) == before
