"""Check the combined, replayable payroll proof used to apply the sick-leave difference."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.insurance import EmployeeInsurance, SiPolicy
from app.services.rule_versions import digest
from app.services.sick_leave_pay import (
    SickLeavePayBandSpec, SickLeavePayConfigError, save_employee_assessment, save_region_rule,
)
from app.services.sick_leave_pay_attendance import SickLeaveAttendance, SickLeaveAttendanceDay
from app.services.sick_leave_payroll_basis import ReviewedSickLeavePayDay, build_sick_leave_payroll_basis
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


@pytest.mark.asyncio
async def test_combines_current_region_and_reviewed_original_without_accepting_stale_minutes(payroll_transactions):
    sample = payroll_transactions
    when = date(2026, 11, 5)
    marked = SickLeaveAttendanceDay(when, scheduled_minutes=480, sick_minutes=240, attendance_ref='approval-proof')
    source = SickLeaveAttendance((marked,), {
        'employee_id': sample.eid, 'start': '2026-11-01', 'end': '2026-11-30', 'digest': 'attendance-proof',
    })
    reviewed = ReviewedSickLeavePayDay(when, 'approval-proof', 'none', None, None, Decimal(25), 'reviewed-item')
    args = dict(employee_id=sample.eid, scheme_id=sample.schemes[0], pay_month='2026-11', attendance=source,
                day_count_basis={'days': '24', 'start_date': '2026-11-01', 'end_date': '2026-11-30'},
                reviewed_days=(reviewed,))

    async with sample.factory() as db:
        policy = await db.scalar(select(SiPolicy).join(EmployeeInsurance, EmployeeInsurance.policy_id == SiPolicy.id)
                                 .where(EmployeeInsurance.employee_id == sample.eid))
        assessment = await save_employee_assessment(db, employee_id=sample.eid, effective_from=when,
            service_months=36, monthly_base=Decimal(7200), source='核对工龄和基数', reason='合成资料', actor_id=sample.aid)
        rule = await save_region_rule(db, policy_code=policy.code, effective_from=when, duration_mode='none',
            bands=[SickLeavePayBandSpec(0, None, Decimal(0), None, Decimal('.50'))],
            reason='测试比例', actor_id=sample.aid)

        result = await build_sick_leave_payroll_basis(db, **args)
        assert result['regions'][0]['policy_id'] == policy.id
        assert result['attendance'] == source.basis
        assert result['calculation']['days'][0]['rule_id'] == rule.id
        assert result['calculation']['days'][0]['assessment_id'] == assessment.id
        assert result['calculation']['days'][0]['refs']['paid_ref'] == 'reviewed-item'
        assert result['calculation']['target_pay'] == '75.00'
        assert result['calculation']['adjustment'] == '50.00'
        assert result['digest'] == digest({key: value for key, value in result.items() if key != 'digest'})
        assert await build_sick_leave_payroll_basis(db, **args) == result

        with pytest.raises(SickLeavePayConfigError, match='逐日核对'):
            await build_sick_leave_payroll_basis(db, **(args | {'reviewed_days': ()}))
        with pytest.raises(SickLeavePayConfigError, match='排班已变化'):
            await build_sick_leave_payroll_basis(db, **(args | {'reviewed_days': (
                replace(reviewed, attendance_ref='old-evidence'),
            )}))
        changed_period = args['day_count_basis'] | {'end_date': '2026-12-01'}
        with pytest.raises(SickLeavePayConfigError, match='人员或考勤期间不同'):
            await build_sick_leave_payroll_basis(db, **(args | {'day_count_basis': changed_period}))
