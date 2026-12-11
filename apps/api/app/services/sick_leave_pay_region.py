"""查明病假发生当天的社保参保地。"""
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select

from app.models.insurance import SiPolicy
from app.services.insurance_coverage import coverage_sources
from app.services.sick_leave_pay import SickLeavePayConfigError


@dataclass(frozen=True)
class SickLeaveInsuranceRegion:
    policy_code: str
    policy_id: int
    policy_effective_from: date
    employee_insurance_id: int | None
    monthly_change_id: int | None


async def load_sick_leave_region(db, employee_id: int, sick_day: date) -> SickLeaveInsuranceRegion:
    legacy, monthly = await coverage_sources(db, (employee_id,), sick_day)
    change = monthly[employee_id].get('si')
    original = None
    if change is not None:
        if change.status != 'active':
            raise SickLeavePayConfigError('病假当天的社保已停缴，请由社保管理员核对参保地。')
        source_policy_id = change.policy_id
    else:
        enrollments = legacy[employee_id]
        if not enrollments:
            raise SickLeavePayConfigError('病假当天缺少社保参保记录，请由社保管理员补齐。')
        if len(enrollments) != 1:
            raise SickLeavePayConfigError('病假当天有多段社保参保记录重叠，请由社保管理员核对。')
        original = enrollments[0]
        source_policy_id = original.policy_id

    region = select(SiPolicy.code).where(SiPolicy.id == source_policy_id).scalar_subquery()
    selected = await db.execute(select(SiPolicy.id, SiPolicy.code, SiPolicy.effective_from, SiPolicy.status)
                                .where(SiPolicy.code == region, SiPolicy.effective_from <= sick_day)
                                .order_by(SiPolicy.effective_from.desc()).limit(1))
    policy = selected.one_or_none()
    if policy is None or policy.status != 'active':
        raise SickLeavePayConfigError('病假当天没有有效的社保参保地政策，请由社保管理员核对。')
    return SickLeaveInsuranceRegion(policy.code, policy.id, policy.effective_from,
                                    original.id if original is not None else None,
                                    change.change_id if change is not None else None)
