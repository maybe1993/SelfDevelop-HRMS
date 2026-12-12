"""PAY-G11/G12/G13，同人按月封顶保底、专项附加扣除与锁定工资的合成回归。"""

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail, SalaryItem
from app.models.payroll_tax_config import PayrollTaxPolicy
from tests.test_annual_payroll_api import december
from tests.test_insurance_payroll_months import record, wages
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_golden_full_attendance import GRANTS, VISIBLE, independent_reader, ledger_row, tax_basis, wage_path
from tests.test_payroll_transactions import accounts, payroll_transactions


ROOT = '/api/v1/payroll'
INSURANCE = '/api/v1/insurance'


@dataclass(frozen=True)
class ExpectedMonth:
    period: str
    si_declared: int
    hf_declared: int
    used: int
    si_paid: int
    hf_paid: int
    taxable_cumulative: int
    tax_cumulative: int
    prior_tax: int
    tax: int
    net: int


UPPER = ExpectedMonth('2026-11', 50000, 60000, 30000, 1500, 300, 93200, 6800, 0, 6800, 91400)
LOWER = ExpectedMonth('2026-12', 500, 800, 1000, 50, 10, 187140, 20508, 6800, 13708, 86232)


def good(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def policies(s, insurance_id, tax_id):
    async with s.factory() as db:
        plan = (await db.execute(select(SiPolicy.__table__).where(SiPolicy.id == insurance_id))).one()
        rates = (await db.execute(select(SiPolicyRate.__table__).where(
            SiPolicyRate.policy_id == insurance_id,
        ).order_by(SiPolicyRate.kind))).all()
        tax = (await db.execute(select(PayrollTaxPolicy.__table__).where(PayrollTaxPolicy.id == tax_id))).one()
        return plan, rates, tax


async def enroll(s, policy_id, expected):
    return await record(s, expected.period, [
        {'component': 'si', 'status': 'active', 'policy_id': policy_id, 'declared_base': str(expected.si_declared)},
        {'component': 'hf', 'status': 'active', 'policy_id': policy_id, 'declared_base': str(expected.hf_declared)},
    ])


async def read_coverage(reader, eid, expected, policy_id, change_id):
    form = good(await reader.get(INSURANCE + '/monthly-changes', params={
        'employee_id': eid, 'effective_month': expected.period,
    }))
    assert (form['employee_id'], form['effective_month']) == (eid, expected.period)
    for part, declared in [('si', expected.si_declared), ('hf', expected.hf_declared)]:
        coverage = form['coverage'][part]
        assert (coverage['status'], coverage['policy_id'], coverage['change_id']) == ('active', policy_id, change_id)
        assert (D(coverage['declared_base']), D(coverage['base_used'])) == (D(declared), D(expected.used))
    result = good(await reader.post(INSURANCE + '/preview', params={'period': expected.period}))
    [employee] = [row for row in result if row['employee_id'] == eid]
    assert employee['ok'] and employee['basis'] == {'si': change_id, 'hf': change_id}
    assert (D(employee['base_used']), D(employee['si_employee']), D(employee['hf_employee'])) == (
        D(expected.used), D(expected.si_paid), D(expected.hf_paid),
    )
    parts = {kind.removesuffix('_employee'): D(value) for kind, value in employee['items'].items()
             if kind.endswith('_employee')}
    assert parts == {kind: D(expected.used) / 100 for kind in (
        'pension', 'medical', 'unemployment', 'work_injury', 'maternity', 'housing',
    )}


def check_amounts(view, expected, status, detail_id):
    assert (view['status'], view['period'], view['id']) == (status, expected.period, detail_id)
    assert (D(view['gross_pay']), D(view['si_employee']), D(view['hf_employee']), D(view['tax']),
            D(view['net_pay']), D(view['final_net_pay'])) == (
        D(100000), D(expected.si_paid), D(expected.hf_paid), D(expected.tax), D(expected.net), D(expected.net),
    )
    assert {line['code']: (line['item_type'], D(line['amount'])) for line in view['items']} == {
        'BASE': ('income', D(100000)),
        'SIHF': ('deduction', D(expected.si_paid + expected.hf_paid)),
        'SI_DECLARED': ('statistical', D(expected.si_declared)),
        'HF_DECLARED': ('statistical', D(expected.hf_declared)),
    }
    explanation = view['tax_explanation']
    wanted = {
        'cumulative_taxable': D(expected.taxable_cumulative), 'cumulative_tax_due': D(expected.tax_cumulative),
        'cumulative_tax_paid_before': D(expected.prior_tax), 'month_tax': D(expected.tax),
        'tax_rate': D('.10' if expected.period == UPPER.period else '.20'),
        'quick_deduction': D(2520 if expected.period == UPPER.period else 16920),
    }
    assert {key: D(explanation[key]) for key in wanted} == wanted


async def wage_snapshot(s, detail_id, expected, change_id, tax_input_id):
    async with s.factory() as db:
        row = await db.get(PayrollDetail, detail_id)
        insurance, tax = row.insurance_basis, row.tax_snapshot
        assert insurance['period'] == expected.period and insurance['changes'] == {'si': change_id, 'hf': change_id}
        # 工资公式中的 si_base / hf_base 保留申报数。封顶保底看同月采用记录，个人缴费看这份锁定快照。
        assert {key: D(value) for key, value in insurance['amounts'].items()} == {
            'si_base': D(expected.si_declared), 'hf_base': D(expected.hf_declared),
            'si_employee': D(expected.si_paid), 'hf_employee': D(expected.hf_paid),
            'si_employer': D(expected.si_paid), 'hf_employer': D(expected.hf_paid),
        }
        assert tax['input_id'] == tax_input_id and tax['period'] == expected.period
        assert D(tax['opening']['cumulative_tax_paid']) == D(expected.prior_tax)
        return insurance, tax


async def trial_and_lock(s, specialist, expected, change_id, tax_input_id):
    before = await ledger_row(s)
    trial = good(await specialist.post(ROOT + '/calculate', json={
        'period': expected.period, 'scheme_id': s.schemes[0], 'employee_ids': [s.eid],
    }))
    assert (trial['employee_count'], D(trial['total_tax']), D(trial['total_net'])) == (1, D(expected.tax), D(expected.net))
    reader = await independent_reader(s, specialist)
    wage = await wage_path(reader, trial['task_id'], s.eid, expected.period)
    draft = good(await reader.get(wage))
    check_amounts(draft, expected, 'draft', draft['id'])
    proof = await wage_snapshot(s, draft['id'], expected, change_id, tax_input_id)
    assert await ledger_row(s) == before
    receipt = good(await specialist.post(f"{ROOT}/tasks/{trial['task_id']}/lock", json={}))
    assert (receipt['task_id'], receipt['status'], receipt['employee_count']) == (trial['task_id'], 'locked', 1)
    fresh = await independent_reader(s, specialist)
    assert fresh.cookies['session_id'] != reader.cookies['session_id']
    assert await wage_path(fresh, trial['task_id'], s.eid, expected.period) == wage
    locked = good(await fresh.get(wage))
    check_amounts(locked, expected, 'locked', draft['id'])
    assert locked['items'] == draft['items'] and locked['tax_explanation'] == draft['tax_explanation']
    assert await wage_snapshot(s, locked['id'], expected, change_id, tax_input_id) == proof
    return fresh, wage, locked, proof


@pytest.mark.asyncio
async def test_pay_g11_g12_g13_payroll_applies_contribution_bounds_and_cumulative_rent_deduction(wages):
    s = wages
    async with s.factory.begin() as db:
        policy_id = await db.scalar(select(EmployeeInsurance.policy_id).where(EmployeeInsurance.employee_id == s.eid))
        db.add_all([
            SalaryItem(scheme_id=s.schemes[0], code=code, name=label, formula=formula, item_type='statistical')
            for code, label, formula in [('SI_DECLARED', '社保申报基数核对', 'si_base'),
                                         ('HF_DECLARED', '公积金申报基数核对', 'hf_base')]
        ])
    tax_inputs = ROOT + '/tax/inputs'
    params_upper = {'employee_id': s.eid, 'period': UPPER.period}
    [tax_upper] = good(await s.a.get(tax_inputs, params=params_upper))['items']
    tax_policy_id = tax_upper['policy_id']
    baseline_policies = await policies(s, policy_id, tax_policy_id)
    assert len(baseline_policies[1]) == 6
    assert all((row.base_floor, row.base_ceiling, row.employee_rate, row.employer_rate)
               == (D(1000), D(30000), D('.01'), D('.01'))
               for row in baseline_policies[1])
    specialist = await role_login(s, GRANTS, VISIBLE)
    me = good(await specialist.get('/api/v1/auth/me'))
    assert me['user_id'] == s.uid and not me['is_super'] and set(me['permissions']) == set(GRANTS)
    upper_change = await enroll(s, policy_id, UPPER)
    await read_coverage(s.b, s.eid, UPPER, policy_id, upper_change)

    # 11 月应税 100000 - 1800 - 5000 = 93200，税为 93200 × 10% - 2520 = 6800。
    reader_upper, upper_path, locked_upper, upper_proof = await trial_and_lock(
        s, specialist, UPPER, upper_change, tax_upper['id'],
    )
    first = await ledger_row(s)
    assert (first.months_paid, first.cumulative_income, first.cumulative_special_deduction,
            first.cumulative_special_additional, first.cumulative_tax_paid) == (11, D(100000), D(1800), D(0), D(6800))
    assert D((await tax_basis(reader_upper, s.eid))['ledger']['cumulative_tax_paid']) == D(6800)
    assert D(upper_proof[1]['after']['cumulative_special_additional']) == 0

    await december(s)
    lower_change = await enroll(s, policy_id, LOWER)
    assert lower_change != upper_change
    params_lower = {'employee_id': s.eid, 'period': LOWER.period}
    [original_lower] = good(await s.a.get(tax_inputs, params=params_lower))['items']
    tax_parameters = deepcopy(original_lower['parameters'])
    tax_parameters['special_additional']['housing_rent'] = '1000'
    tax_lower = good(await s.a.post(tax_inputs, json={
        **params_lower, 'policy_id': tax_policy_id, 'parameters': tax_parameters, 'reason': 'PAY-G13 演示住房租金扣除',
    }), 201)
    assert tax_lower['version'] == original_lower['version'] + 1 and tax_lower['id'] != original_lower['id']
    await read_coverage(s.b, s.eid, LOWER, policy_id, lower_change)

    # 12 月累计应税 200000 - 1860 - 10000 - 1000 = 187140，累计税 20508，扣前期税 6800 后本月 13708。
    fresh, _, _, lower_proof = await trial_and_lock(s, specialist, LOWER, lower_change, tax_lower['id'])
    _, tax_after = lower_proof
    assert D(tax_after['opening']['cumulative_special_deduction']) == D(1800)
    assert D(tax_after['after']['cumulative_special_deduction']) == D(1860)
    assert D(tax_after['opening']['cumulative_special_additional']) == 0
    assert D(tax_after['after']['cumulative_special_additional']) == D(1000)
    assert good(await fresh.get(upper_path)) == locked_upper
    assert await wage_snapshot(s, locked_upper['id'], UPPER, upper_change, tax_upper['id']) == upper_proof
    await read_coverage(fresh, s.eid, UPPER, policy_id, upper_change)
    await read_coverage(fresh, s.eid, LOWER, policy_id, lower_change)
    assert good(await fresh.get(tax_inputs, params=params_upper))['items'] == [tax_upper]
    versions = good(await fresh.get(tax_inputs, params=params_lower))['items']
    assert [row['id'] for row in versions] == [tax_lower['id'], original_lower['id']]
    assert D(versions[0]['parameters']['special_additional']['housing_rent']) == D(1000)
    assert versions[1] == original_lower
    assert await policies(s, policy_id, tax_policy_id) == baseline_policies

    final = await ledger_row(s)
    assert (final.id, final.version, final.months_paid) == (first.id, first.version + 1, 12)
    wanted_ledger = {'cumulative_income': D(200000), 'cumulative_special_deduction': D(1860),
                     'cumulative_special_additional': D(1000), 'cumulative_tax_paid': D(20508)}
    view = (await tax_basis(fresh, s.eid))['ledger']
    assert view['verified'] and view['months_paid'] == 12
    assert {key: D(view[key]) for key in wanted_ledger} == wanted_ledger
    assert {key: getattr(final, key) for key in wanted_ledger} == wanted_ledger
