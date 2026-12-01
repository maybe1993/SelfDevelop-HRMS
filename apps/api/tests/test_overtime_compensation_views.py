"""员工月考勤与人事日报共同核对已经启用的加班补偿依据。"""
from decimal import Decimal

import pytest
from tests.rbac_client import patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_monthly_salary_rate_segments_flow import rates_case, recalculate_attendance
from tests.test_payroll_overtime_compensation import overtime_case, enable, result_day
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_employee_and_hr_see_the_same_individually_verified_paid_minutes(overtime_case):
    case = overtime_case
    await enable(case, 16, 'ot_pay', '2.5')
    await recalculate_attendance(case)
    record = await result_day(case, 16)
    hr = await case.a.get(f'/api/v1/attendance/records/{record.id}/detail')
    assert hr.status_code == 200
    view = hr.json()['record']['overtime_compensation']
    assert view['state'] == 'verified' and view['pay_mode'] == 'ot_pay'
    assert Decimal(view['ratio']) == Decimal('2.5') and view['effective_minutes'] == 60

    original = (await case.a.get('/api/v1/rbac/users', params={'user_id': case.uid})).json()['items'][0]['employee_id']
    try:
        assert (await patch_user(case.a, case.uid, {'employee_id': case.eid})).status_code == 200
        worker = await role_login(case, ['portal:access'], {})
        result = await worker.get('/api/v1/my/attendance/summary', params={'period': '2026-11'})
        assert result.status_code == 200
        days = {r['work_date']: r for r in result.json()['days']}
        assert days['2026-11-16']['overtime_compensation'] == view
        assert 'source_records' not in view and 'digest' not in view
        assert days['2026-11-02']['overtime_compensation'] is None
    finally:
        restore = {'clear_employee': True} if original is None else {'employee_id': original}
        assert (await patch_user(case.a, case.uid, restore)).status_code == 200
