"""工资按所选期间核对档案，不能按今天的状态漏算历史工资。"""
from datetime import date, datetime, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail
from app.models.system import Employee
from tests.test_payroll_transactions import accounts, payroll_transactions


@pytest.mark.asyncio
async def test_future_salary_profile_does_not_change_earlier_payroll(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        db.add(SalaryProfile(employee_id=s.eid, effective_from=date(2026, 12, 1),
                             monthly_salary=D('200000'), status='active'))
        await db.commit()
    result = await s.retrial(0)
    assert result.status_code == 200, result.text
    async with s.factory() as db:
        detail = (await db.execute(select(PayrollDetail).where(
            PayrollDetail.task_id == s.tids[0]))).scalar_one()
        assert detail.gross_pay == D('100000'), '12月才生效的工资不能用于11月'


@pytest.mark.asyncio
async def test_former_employee_can_recalculate_employment_month(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        employee = await db.get(Employee, s.eid)
        employee.status = 'left'
        employee.leave_date = datetime(2026, 12, 1, tzinfo=timezone.utc)
        await db.commit()
    result = await s.retrial(0)
    assert result.status_code == 200, result.text
    assert result.json()['task_id'] == s.tids[0]


@pytest.mark.asyncio
async def test_selected_employee_outside_employment_period_refuses_whole_trial(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        employee = await db.get(Employee, s.eid)
        employee.status = 'left'
        employee.leave_date = datetime(2026, 10, 31, tzinfo=timezone.utc)
        await db.commit()
    result = await s.retrial(0)
    assert result.status_code == 404 and '任职日期' in result.json()['message'], result.text
    async with s.factory() as db:
        detail = (await db.execute(select(PayrollDetail).where(
            PayrollDetail.task_id == s.tids[0]))).scalar_one()
        assert detail.gross_pay == D('100000') and detail.status != 'locked'
