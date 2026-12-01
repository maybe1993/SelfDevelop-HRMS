"""经办明确发现合同金额有差异后，试算与锁定均须等本次工资标准核对清楚。"""
import pytest
from sqlalchemy import select

from app.models.hr import SalaryProfile
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_salary_contract_basis import clear, paper, path


@pytest.mark.asyncio
async def test_registered_difference_blocks_wage_until_amount_is_checked(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        profile = await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))
        url = path(s.eid, profile.id)
        original = str(profile.monthly_salary)
    lock_url = f'/api/v1/payroll/tasks/{s.tids[0]}/lock'
    try:
        marked = await s.a.post(url, json=paper('90000'))
        assert marked.status_code == 201
        locked = await s.a.post(lock_url, json={})
        assert locked.status_code == 409 and '合同金额不一致' in locked.text
        trial = await s.retrial(0)
        assert trial.status_code == 404 and '合同金额不一致' in trial.text
        corrected = await s.a.post(url, json=paper(original, version=1))
        assert corrected.status_code == 201
        assert (await s.retrial(0)).status_code == 200
        assert (await s.a.post(lock_url, json={})).status_code == 200
    finally:
        async with s.factory() as db:
            await clear(db,s.eid)
            await db.commit()
