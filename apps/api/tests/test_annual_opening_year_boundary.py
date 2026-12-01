"""旧期初年度边界：真实保存接口，保留上年待扣，不将上年金额误抵本年。"""
from copy import deepcopy
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.annual_payment import AnnualBalanceEvent, AnnualPaymentPlan, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.hr import LifecycleEvent, SalaryProfile
from app.models.insurance import EmployeeInsurance
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import Employee
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions


MODELS = (AnnualPaymentPlan, AnnualPayrollRecord, AnnualBalanceEvent, AnnualRecoveryRegistration,
          AnnualRecoveryEvent, SalaryProfile, EmployeeInsurance, PayrollTask, PayrollDetail,
          PayrollDetailItem, PayslipIssue, TaxLedger, PayrollTaxInput, PayrollTaxPolicy)
GUARD_MODELS = tuple(model for model in MODELS if model is not AnnualPaymentPlan)
CASES = [
    pytest.param('2025-12', '1.00', [], 422, id='prior-december-positive-current-year-paid'),
    pytest.param('2025-12', '0.00', [
        dict(period='2025-11', category='social_insurance', amount='10.00',
             label='原十一月个人社保垫付', tax_treatment='contribution_month'),
        dict(period='2025-12', category='housing_fund', amount='20.00',
             label='原十二月个人公积金垫付', tax_treatment='contribution_month'),
    ], 201, id='prior-december-zero-current-year-paid-keeps-old-debt'),
    pytest.param('2026-01', '1.00', [], 201, id='current-year-positive-paid-normal'),
]


async def source_state(s):
    async with s.factory() as db:
        result = {}
        for model in MODELS:
            rows = (await db.execute(select(model.__table__).order_by(model.id))).mappings().all()
            result[model.__tablename__] = {row['id']: deepcopy(dict(row)) for row in rows}
        return result


def same_sources(actual, expected):
    unchanged = actual == expected
    assert unchanged, '原工资、税费、年度采用或来源记录出现额外变化'


@pytest_asyncio.fixture
async def opening_year_writer(payroll_transactions):
    s = payroll_transactions
    s.opening_year_employee = None
    try:
        # 原工资由正常接口实际锁定，不能改一个status冒充已锁定工资保护。
        locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
        assert locked.status_code == 200
        async with s.factory() as db:
            detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
            assert detail.status == 'locked' and detail.tax > 0
            assert await db.scalar(select(TaxLedger.id).where(TaxLedger.employee_id == s.eid))
        response = await s.a.post('/api/v1/hr/employees', json=dict(employee_no='OPEN-' + uuid4().hex[:12],
            name='期初跨年核对合成员工', hire_date='2025-01-01'))
        assert response.status_code == 201
        s.opening_year_employee = response.json()['id']
        path = f'/api/v1/hr/employees/{s.opening_year_employee}/salary-profiles'
        previous = await s.a.get(path)
        assert previous.status_code == 200
        response = await s.a.put(f'/api/v1/hr/employees/{s.opening_year_employee}/salary-profile', json=dict(
            expected_configuration_token=previous.json()['configuration_token'], effective_from='2026-01-01',
            monthly_salary=None, annual_salary='120000', annual_payout_mode='quarterly', monthly_payout_ratio='0'))
        assert response.status_code == 200
        yield s
    finally:
        if s.opening_year_employee is not None:
            async with s.factory() as db:
                for model in (AnnualPaymentPlan, SalaryProfile, LifecycleEvent):
                    await db.execute(delete(model).where(model.employee_id == s.opening_year_employee))
                await db.execute(delete(Employee).where(Employee.id == s.opening_year_employee))
                await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize('through,paid,pending,expected_status', CASES)
async def test_opening_current_year_paid_cannot_precede_the_year(opening_year_writer, through, paid, pending, expected_status):
    s = opening_year_writer
    path = f'/api/v1/hr/employees/{s.opening_year_employee}/annual-payment-plans?year=2026'
    previous = await s.a.get(path)
    assert previous.status_code == 200
    body = dict(expected_configuration_token=previous.json()['configuration_token'],
        month_ratios=[dict(month=12, ratio='1')], reason='旧期初年度范围核对',
        opening_balance=dict(through_period=through, paid_annual=paid, pending_deductions=pending))
    before = await source_state(s)
    response = await s.a.post(path, json=body)
    after = await source_state(s)
    guards_unchanged = all(before[model.__tablename__] == after[model.__tablename__] for model in GUARD_MODELS)
    print('ANNUAL_OPENING_YEAR_BOUNDARY ' + json.dumps(dict(
        case='prior_year_positive' if expected_status == 422 else 'prior_year_zero_with_debt' if pending else 'current_year_positive',
        actual_status=response.status_code, expected_status=expected_status,
        business_unchanged=before == after, old_wage_tax_and_annual_sources_unchanged=guards_unchanged,
        annual_plan_added=len(after['payroll_annual_plan'].keys() - before['payroll_annual_plan'].keys()),
    ), sort_keys=True))
    assert response.status_code == expected_status
    if expected_status == 422:
        assert response.json()['code'] == 'ANNUAL_OPENING_INVALID'
        same_sources(after, before)
    else:
        assert guards_unchanged
        expected = deepcopy(before)
        row_id = response.json()['id']
        row = after['payroll_annual_plan'][row_id]
        valid = (row_id not in before['payroll_annual_plan'] and row['employee_id'] == s.opening_year_employee
                 and row['year'] == 2026 and row['version'] == 1 and row['created_by'] == s.aid
                 and row['opening_balance']['through_period'] == through and row['opening_balance']['paid_annual'] == paid
                 and row['month_ratios'] == [{'month': 12, 'ratio': '1'}]
                 and row['reason'] == body['reason'] and len(row['digest']) == 64)
        assert valid, '计划只应保存指定员工、年度、月份和期初金额'
        saved = row['opening_balance']['pending_deductions']
        assert len(saved) == len(pending)
        for index, (actual, original) in enumerate(zip(saved, pending)):
            assert all(actual[key] == value for key, value in original.items())
            assert actual['order'] == index and len(actual['tax_source_token']) == 64
        expected['payroll_annual_plan'][row_id] = row
        same_sources(after, expected)
