"""病假发生日参保地取自生效记录，与公积金及工资归属月分开。"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.insurance import EmployeeInsurance, SiPolicy
from app.models.insurance_change import InsuranceMonthlyChange, InsuranceMonthlyComponent
from app.services.sick_leave_pay import SickLeavePayConfigError
from app.services.sick_leave_pay_region import load_sick_leave_region
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


pytestmark = pytest.mark.asyncio


async def make_policy(db, *, starts, code=None, status='active'):
    policy = SiPolicy(code=code or f'SICK-{uuid4().hex[:18]}', name='演示参保地规则',
                      effective_from=starts, status=status)
    db.add(policy)
    await db.flush()
    return policy


async def record_change(db, case, month, component, policy=None):
    row = InsuranceMonthlyChange(employee_id=case.eid, effective_month=month, request_id=str(uuid4()),
                                 reason='核对病假发生日的参保地', actor_id=case.aid)
    db.add(row)
    await db.flush()
    db.add(InsuranceMonthlyComponent(change_id=row.id, component=component,
                                     status='stopped' if policy is None else 'active',
                                     policy_id=policy.id if policy is not None else None,
                                     declared_base=Decimal('10000') if policy is not None else None))
    await db.flush()
    return row.id


async def original_record(db, eid):
    return await db.scalar(select(EmployeeInsurance).where(EmployeeInsurance.employee_id == eid))


async def test_sick_day_selects_region_and_its_version_independently_of_housing(payroll_transactions):
    case = payroll_transactions
    async with case.factory() as db:
        original = await original_record(db, case.eid)
        source_policy = await db.get(SiPolicy, original.policy_id)
        next_region = await make_policy(db, starts=date(2026, 10, 1))
        next_version = await make_policy(db, starts=date(2026, 12, 8), code=next_region.code)
        await record_change(db, case, '2026-11', 'hf', next_region)
        change_id = await record_change(db, case, '2026-12', 'si', next_region)

        november = await load_sick_leave_region(db, case.eid, date(2026, 11, 30))
        assert (november.policy_code, november.policy_id) == (source_policy.code, source_policy.id)
        assert november.employee_insurance_id == original.id and november.monthly_change_id is None
        december = await load_sick_leave_region(db, case.eid, date(2026, 12, 1))
        assert december.policy_code == next_region.code and december.policy_id == next_region.id
        assert december.employee_insurance_id is None and december.monthly_change_id == change_id
        after_change = await load_sick_leave_region(db, case.eid, date(2026, 12, 8))
        assert after_change.policy_id == next_version.id and after_change.policy_effective_from == date(2026, 12, 8)


async def test_sick_day_missing_overlapping_and_stopped_coverage_needs_review(payroll_transactions):
    case = payroll_transactions
    async with case.factory() as db:
        original = await original_record(db, case.eid)
        with pytest.raises(SickLeavePayConfigError, match='缺少社保参保记录'):
            await load_sick_leave_region(db, case.eid, date(2025, 12, 31))
        db.add(EmployeeInsurance(employee_id=case.eid, policy_id=original.policy_id, effective_from=date(2026, 11, 1),
                                 declared_base=Decimal('10000'), base_year=2026, status='active'))
        await db.flush()
        with pytest.raises(SickLeavePayConfigError, match='参保记录重叠'):
            await load_sick_leave_region(db, case.eid, date(2026, 11, 1))
        await record_change(db, case, '2026-12', 'si')
        with pytest.raises(SickLeavePayConfigError, match='社保已停缴'):
            await load_sick_leave_region(db, case.eid, date(2026, 12, 1))


async def test_sick_day_does_not_fall_back_to_an_old_policy_when_latest_is_inactive(payroll_transactions):
    case = payroll_transactions
    async with case.factory() as db:
        original = await original_record(db, case.eid)
        policy = await db.get(SiPolicy, original.policy_id)
        await make_policy(db, starts=date(2026, 11, 15), code=policy.code, status='archived')
        assert (await load_sick_leave_region(db, case.eid, date(2026, 11, 14))).policy_id == policy.id
        with pytest.raises(SickLeavePayConfigError, match='没有有效的社保参保地政策'):
            await load_sick_leave_region(db, case.eid, date(2026, 11, 15))
