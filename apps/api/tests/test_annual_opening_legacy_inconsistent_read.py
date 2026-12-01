"""旧不一致期初的兼容保护；旧签名行是明确夹具，不冒充新API允许保存。"""
from copy import deepcopy
from datetime import date, timedelta
import json

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.api.annual_payments import _signed, _values
from app.api.hr import _salary_profile_values
from app.models.annual_payment import AnnualPaymentPlan
from app.models.attendance import DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask
from app.models.payroll_tax_config import PayrollTaxInput
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_annual_opening_year_boundary import opening_year_writer, source_state, same_sources


@pytest_asyncio.fixture
async def legacy_inconsistent_opening(opening_year_writer):
    s = opening_year_writer
    eid = s.opening_year_employee
    s.legacy_opening_scheme = None
    try:
        # 完整准备试算的前置资料，不能因缺参保/排班/个税而碰巧得到拒绝。
        async with s.factory() as db:
            insurance = await db.scalar(select(EmployeeInsurance).where(EmployeeInsurance.employee_id == s.eid))
            tax = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))
            shift = await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id == s.eid).limit(1))
            insurance_body = dict(employee_id=eid, policy_id=insurance.policy_id, effective_from='2026-01-01',
                declared_base=str(insurance.declared_base))
            tax_body = dict(employee_id=eid, period='2026-11', policy_id=tax.policy_id,
                parameters=deepcopy(tax.parameters), reason='旧期初兼容样本的正常个税准备')
        response = await s.a.post('/api/v1/insurance/enrollments', json=insurance_body)
        assert response.status_code == 201
        response = await s.a.post('/api/v1/payroll/tax/inputs', json=tax_body)
        assert response.status_code == 201
        days = [date(2026, 11, 1) + timedelta(days=offset) for offset in range(30)]
        response = await s.a.post('/api/v1/attendance/schedule/assign', json=dict(items=[
            dict(employee_id=eid, work_date=day.isoformat(), shift_id=shift) for day in days]))
        assert response.status_code == 200
        async with s.factory() as db:
            # 仅合成原卡准备；考勤计算走正常API，不直接制造计算结果。
            for day in days:
                for side, minute in [('punch_in', 540), ('punch_out', 1080)]:
                    db.add(PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                        source_system='csv', external_id=f'legacy-opening-{eid}-{day}-{side}', content_hash='d' * 64))
            await db.commit()
        response = await s.a.post('/api/v1/attendance/calculate', json=dict(employee_ids=[eid],
            start_date='2026-11-01', end_date='2026-11-30'))
        assert response.status_code == 200 and response.json()['computed_days'] == 30
        response = await s.a.post('/api/v1/payroll/schemes', json=dict(code=f'legacy_opening_{eid}',
            name='旧期初兼容试算方案', effective_from='2026-01-01'))
        assert response.status_code == 201
        s.legacy_opening_scheme = response.json()['id']
        s.schemes.append(s.legacy_opening_scheme)
        for code, name, formula, kind in (
            ('BASE', '常规工资', 'base_salary', 'income'),
            ('SIHF', '个人社保公积金', 'si_employee + hf_employee', 'deduction'),
            ('ANN', '年度集中发放', 'annual_payment', 'income'),
            ('PRIOR', '以前待扣款本期扣回', 'annual_prior_repayment', 'deduction'),
        ):
            response = await s.a.post(f'/api/v1/payroll/schemes/{s.legacy_opening_scheme}/items',
                json=dict(code=code, name=name, formula=formula, item_type=kind))
            assert response.status_code == 201
        assert (await s.a.post(f'/api/v1/payroll/schemes/{s.legacy_opening_scheme}/publish', json={})).status_code == 200
        async with s.factory() as db:
            profiles = (await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id == eid)
                        .order_by(SalaryProfile.id))).all()
            # 原R18真实保存已复现此组合。本测试明确构造旧版对应的有效签名行，
            # 不通过新API保存错误值，也不构造假的工资锁定或旧工资proof。
            row = AnnualPaymentPlan(employee_id=eid, year=2026, version=1,
                month_ratios=[{'month': 12, 'ratio': '1'}],
                salary_profiles=[_salary_profile_values(profile) for profile in profiles],
                reason='旧版已保存的不一致期初样本', created_by=s.aid,
                opening_balance={'through_period': '2025-12', 'paid_annual': '1.00', 'pending_deductions': []})
            row.digest = _signed(_values(row))
            db.add(row)
            await db.commit()
            s.legacy_opening_plan = row.id
        yield s
    finally:
        async with s.factory() as db:
            if s.legacy_opening_scheme is not None:
                tasks = select(PayrollTask.id).where(PayrollTask.scheme_id == s.legacy_opening_scheme)
                details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(tasks))
                await db.execute(delete(PayrollDetailItem).where(PayrollDetailItem.detail_id.in_(details)))
                await db.execute(delete(PayrollDetail).where(PayrollDetail.task_id.in_(tasks)))
                await db.execute(delete(PayrollTask).where(PayrollTask.scheme_id == s.legacy_opening_scheme))
            for model in (DailyAttendance, PunchRecord, ShiftSchedule, EmployeeInsurance, PayrollTaxInput):
                await db.execute(delete(model).where(model.employee_id == eid))
            await db.commit()


@pytest.mark.asyncio
async def test_legacy_inconsistent_opening_reads_original_and_blocks_calculate_and_recovery(legacy_inconsistent_opening):
    s = legacy_inconsistent_opening
    eid = s.opening_year_employee
    path = f'/api/v1/hr/employees/{eid}/annual-payment-plans?year=2026'
    before = await source_state(s)
    history = await s.a.get(path)
    assert history.status_code == 200
    saved, = history.json()['items']
    assert saved['id'] == s.legacy_opening_plan
    assert saved['opening_balance'] == {'through_period': '2025-12', 'paid_annual': '1.00', 'pending_deductions': []}
    same_sources(await source_state(s), before)
    calculated = await s.a.post('/api/v1/payroll/calculate', json=dict(period='2026-11',
        scheme_id=s.legacy_opening_scheme, employee_ids=[eid]))
    assert calculated.status_code == 409
    assert calculated.json()['code'] == 'PAYROLL_ANNUAL_REVIEW_REQUIRED'
    assert '本年已发年度款' in calculated.json()['message'] and '上年12月' in calculated.json()['message']
    same_sources(await source_state(s), before)
    recovery = await s.a.get(f'/api/v1/payroll/annual-recoveries/{eid}', params={'year': 2026})
    assert recovery.status_code == 409
    assert recovery.json()['code'] == 'ANNUAL_RECOVERY_CHANGED'
    assert '核对' in recovery.json()['message']
    after = await source_state(s)
    print('LEGACY_INCONSISTENT_OPENING_READ ' + json.dumps(dict(
        legacy_fixture_signed_row=True, history_status=history.status_code,
        calculate_status=calculated.status_code, recovery_status=recovery.status_code,
        all_financial_rows_unchanged=after == before,
        legacy_plan_all_fields_unchanged=after['payroll_annual_plan'] == before['payroll_annual_plan'],
    ), sort_keys=True))
    same_sources(after, before)
