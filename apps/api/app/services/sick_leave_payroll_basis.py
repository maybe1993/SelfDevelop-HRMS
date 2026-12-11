"""Combine the recorded sources before writing a sick-leave adjustment to payroll."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.services.rule_versions import digest
from app.services.sick_leave_pay import SickLeavePayConfigError
from app.services.sick_leave_pay_attendance import SickLeaveAttendance
from app.services.sick_leave_pay_calculation import SickLeavePayDay, calculate_sick_leave_pay
from app.services.sick_leave_pay_region import load_sick_leave_region


@dataclass(frozen=True)
class ReviewedSickLeavePayDay:
    day: date
    attendance_ref: str
    duration_mode: str
    duration_days: Decimal | None
    duration_ref: str | None
    already_paid: Decimal
    paid_ref: str


async def build_sick_leave_payroll_basis(db, *, employee_id: int, scheme_id: int, pay_month: str,
                                        day_count_basis: dict, attendance: SickLeaveAttendance,
                                        reviewed_days: tuple[ReviewedSickLeavePayDay, ...]) -> dict | None:
    """Caller holds the same source lock in trial and finalization."""
    if not attendance.days and not reviewed_days:
        return None
    original = {day.day: day for day in reviewed_days}
    if len(original) != len(reviewed_days) or original.keys() != {day.sick_day for day in attendance.days}:
        raise SickLeavePayConfigError('请逐日核对原工资已计入的病假工资，日期须与本次采用的病假一致。')
    if (attendance.basis.get('employee_id') != employee_id
            or attendance.basis.get('start') != day_count_basis.get('start_date')
            or attendance.basis.get('end') != day_count_basis.get('end_date')):
        raise SickLeavePayConfigError('病假和折算天数采用的人员或考勤期间不同，请重新核对。')
    divisor_ref = digest(day_count_basis)
    divisor = Decimal(day_count_basis['days'])
    days, regions = [], []
    for day in attendance.days:
        reviewed = original[day.sick_day]
        if reviewed.attendance_ref != day.attendance_ref:
            raise SickLeavePayConfigError(f'{day.sick_day}的病假或排班已变化，请重新核对原工资已计入的金额。')
        region = await load_sick_leave_region(db, employee_id, day.sick_day)
        region_proof = dict(day=day.sick_day.isoformat(), code=region.policy_code, policy_id=region.policy_id,
            effective_from=region.policy_effective_from.isoformat(), employee_insurance_id=region.employee_insurance_id,
            monthly_change_id=region.monthly_change_id)
        regions.append(region_proof)
        days.append(SickLeavePayDay(day.sick_day, region.policy_code, day.scheduled_minutes, day.sick_minutes, divisor,
            reviewed.already_paid, day.attendance_ref, digest(region_proof), divisor_ref, reviewed.paid_ref,
            reviewed.duration_mode, reviewed.duration_days, reviewed.duration_ref))

    calculation = await calculate_sick_leave_pay(db, employee_id=employee_id, scheme_id=scheme_id,
                                                 pay_month=pay_month, days=days)
    basis = dict(version=1, attendance=attendance.basis, day_count=day_count_basis, regions=regions,
                 calculation=calculation)
    return dict(basis, digest=digest(basis))
