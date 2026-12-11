"""按员工预检原锁定工资的重开资格，供内部办理入口复用。"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Forbidden
from app.models.payroll import PayrollDetail, PayrollTask
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.payroll_month_start import employees_with_started_next_payroll_month
from app.services.payroll_state import DETAIL_ADJUSTED, DETAIL_LOCKED, TASK_LOCKED
from app.services.permissions import Principal
from app.services.secondment import split_payroll_predicate


@dataclass(frozen=True)
class PayrollReopenEligibility:
    employee_id: int
    detail_id: int
    status: Literal['eligible', 'next_month_started', 'period_needs_review']

    @property
    def eligible(self) -> bool:
        return self.status == 'eligible'


async def preview_payroll_reopen(
    db: AsyncSession, principal: Principal, task_id: int, employee_ids: Collection[int],
) -> list[PayrollReopenEligibility]:
    """只列选中且能查看整份工资的员工。生效前须在员工行锁内重新核对。"""
    # 这里只适用现有工资读取规则。正式重开入口还须检查当时的登录和专用授权。
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    if not employee_ids:
        return []

    access = await employee_access(db, principal)
    stmt = (
        select(PayrollDetail.employee_id, PayrollDetail.id, PayrollTask.period)
        .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
        .where(
            PayrollTask.id == task_id,
            PayrollTask.status == TASK_LOCKED,
            PayrollDetail.status.in_((DETAIL_LOCKED, DETAIL_ADJUSTED)),
            PayrollDetail.period == PayrollTask.period,
            PayrollDetail.employee_id.in_(employee_ids),
            PayrollDetail.employee_id.in_(access.employee_ids()),
        )
        .order_by(PayrollDetail.employee_id)
    )
    if not access.unrestricted:
        stmt = stmt.where(~split_payroll_predicate())

    rows = (await db.execute(stmt)).all()
    if not rows:
        # 不查无权员工的下月事实，也不区分不存在、无权或没有可选工资单。
        return []

    period = rows[0].period
    try:
        date.fromisoformat(f'{period}-01')
    except ValueError:
        return [PayrollReopenEligibility(employee_id, detail_id, 'period_needs_review')
                for employee_id, detail_id, _ in rows]

    started = await employees_with_started_next_payroll_month(
        db, period, [employee_id for employee_id, _, _ in rows],
    )
    return [
        PayrollReopenEligibility(employee_id, detail_id,
                                 'next_month_started' if employee_id in started else 'eligible')
        for employee_id, detail_id, _ in rows
    ]
