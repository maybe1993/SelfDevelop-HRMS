"""PAY-G15，两类缴费都缺依据时保留原试算，只在服务器隔离库运行。"""

from decimal import Decimal

import pytest

from tests.test_insurance_payroll_months import MONTH, ROOT, wages
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_golden_full_attendance import VISIBLE, independent_reader
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions


def good(response):
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_specialist_cannot_replace_existing_wage_when_both_contribution_sources_are_missing(wages):
    case = wages
    grants = ['payroll:read', 'payroll:calculate']
    specialist = await role_login(case, grants, VISIBLE)
    identity = good(await specialist.get(ROOT + '/auth/me'))
    assert identity['user_id'] == case.uid and not identity['is_super']
    assert set(identity['permissions']) == set(grants)

    trial_body = dict(period=MONTH, scheme_id=case.schemes[0], employee_ids=[case.eid])
    accepted = good(await specialist.post(ROOT + '/payroll/calculate', json=trial_body))
    assert accepted['task_id'] == case.tids[0] and accepted['employee_count'] == 1
    task_path = f"{ROOT}/payroll/tasks/{accepted['task_id']}/details"
    [own] = good(await specialist.get(task_path))['items']
    assert own['employee_id'] == case.eid and own['period'] == MONTH
    wage_path = f"{ROOT}/payroll/details/{own['id']}"
    original = good(await specialist.get(wage_path))
    assert (Decimal(original['si_employee']), Decimal(original['hf_employee'])) == (500, 100)
    financial_before = await protected_rows(case)
    assert financial_before[3] == [], '本例原有草稿，尚未锁定或登记个税台账'

    enrollments_path = ROOT + '/insurance/enrollments'
    enrollment_params = {'employee_id': case.eid}
    [enrollment] = good(await case.a.get(enrollments_path, params=enrollment_params))
    assert enrollment['effective_to'] is None
    # 用正常入口结束原区间，保留历史，不登记按月停缴。
    closed = good(await case.a.post(f"{enrollments_path}/{enrollment['id']}/close",
                                   params={'effective_to': MONTH + '-01'}))
    assert closed['enrollment_id'] == enrollment['id'] and not closed['idempotent']

    coverage_path = ROOT + '/insurance/monthly-changes'
    coverage_params = {'employee_id': case.eid, 'effective_month': MONTH}
    tax_path = f'{ROOT}/payroll/tax/employees/{case.eid}/basis'
    initial_reader = await independent_reader(case, specialist)
    missing = good(await initial_reader.get(coverage_path, params=coverage_params))
    assert missing['items'] == []
    assert set(missing['coverage']) == {'si', 'hf'}
    for part in ('si', 'hf'):
        coverage = missing['coverage'][part]
        assert coverage['status'] == 'missing' and coverage['change_id'] is None
        assert coverage['declared_base'] is None and coverage['base_used'] is None
        assert '缺少有效的参保记录或政策' in coverage['review_message']
    draft_after_close = good(await initial_reader.get(wage_path))
    assert draft_after_close['status'] == 'draft' and draft_after_close['attendance_needs_refresh']
    assert Decimal(draft_after_close['si_employee']) + Decimal(draft_after_close['hf_employee']) == 600
    assert draft_after_close['items'] == original['items']
    payroll_page = good(await initial_reader.get(task_path))
    assert good(await initial_reader.get(tax_path, params={'period': MONTH}))['ledger'] is None

    refusal = await specialist.post(ROOT + '/payroll/calculate', json=trial_body)
    assert refusal.status_code == 404, refusal.text
    problem = refusal.json()
    assert problem['code'] == 'NOT_FOUND' and '社保缺少有效的参保记录或政策' in problem['message']
    assert 'task_id' not in problem and 'total_net' not in problem

    reader = await independent_reader(case, specialist)
    assert reader.cookies['session_id'] != initial_reader.cookies['session_id']
    assert good(await reader.get(wage_path)) == draft_after_close
    assert good(await reader.get(task_path)) == payroll_page
    assert good(await reader.get(coverage_path, params=coverage_params)) == missing
    assert good(await reader.get(enrollments_path, params=enrollment_params)) == [
        {**enrollment, 'effective_to': MONTH + '-01'},
    ]
    assert good(await reader.get(tax_path, params={'period': MONTH}))['ledger'] is None
    assert await protected_rows(case) == financial_before
