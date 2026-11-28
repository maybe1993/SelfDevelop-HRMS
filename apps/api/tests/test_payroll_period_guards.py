"""工资期间和员工任职资料无法核对时，不能写入工资或累计。"""
from datetime import date
import pytest
from app.models.system import Employee
from app.models.payroll import SalaryScheme
from tests.test_payroll_transactions import accounts, payroll_transactions, read_state


@pytest.mark.asyncio
@pytest.mark.parametrize('period', ['2026-00', '2026-13', '0000-01'])
async def test_invalid_payroll_period_returns_clear_error_without_changes(payroll_transactions, period):
    s = payroll_transactions
    before = await read_state(s)
    result = await s.a.post('/api/v1/payroll/calculate', json=dict(period=period, scheme_id=s.schemes[0], employee_ids=[s.eid]))
    assert result.status_code in (404, 422), result.text
    assert await read_state(s) == before


@pytest.mark.asyncio
async def test_invalid_tax_period_has_plain_chinese_explanation(payroll_transactions):
    s = payroll_transactions
    before = await read_state(s)
    result = await s.a.get(f'/api/v1/payroll/tax/employees/{s.eid}/basis?period=0000-01')
    assert result.status_code == 404 and '日期' in result.json()['message'], result.text
    assert await read_state(s) == before


@pytest.mark.asyncio
async def test_future_scheme_cannot_be_used_for_earlier_payroll(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        scheme = await db.get(SalaryScheme, s.schemes[0])
        scheme.effective_from = date(2026, 12, 1)
        await db.commit()
    before = await read_state(s)
    result = await s.retrial(0)
    assert result.status_code == 404 and '方案' in result.json()['message'] and '生效' in result.json()['message'], result.text
    assert await read_state(s) == before


@pytest.mark.asyncio
async def test_departure_date_missing_after_trial_blocks_lock_without_writes(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        employee = await db.get(Employee, s.eid)
        employee.status = 'left'
        employee.leave_date = None
        await db.commit()
    before = await read_state(s)
    result = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
    assert result.status_code == 409 and result.json()['code'] == 'PAYROLL_TAX_CHANGED', result.text
    assert '离职日期' in result.json()['message']
    assert await read_state(s) == before
