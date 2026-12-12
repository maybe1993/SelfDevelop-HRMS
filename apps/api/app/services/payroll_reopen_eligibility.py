"""按员工预检原锁定工资的重开资格，供内部办理入口复用。"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Literal

from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Forbidden
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.system import Employee
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.payroll_current_detail import current_payroll_detail
from app.services.payroll_month_start import employees_with_started_next_payroll_month
from app.services.payroll_state import DETAIL_ADJUSTED, DETAIL_LOCKED, TASK_LOCKED
from app.services.permissions import Principal
from app.services.secondment import split_payroll_predicate


@dataclass(frozen=True)
class PayrollReopenEligibility:
    employee_id: int
    detail_id: int
    status: Literal['eligible', 'next_month_started', 'period_needs_review', 'annual_used_later']
    revision_no: int

    @property
    def eligible(self) -> bool:
        return self.status == 'eligible'


async def _accessible_locked_details(db: AsyncSession, principal: Principal, task_id: int):
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    access = await employee_access(db, principal)
    stmt = (
        select(PayrollDetail.employee_id, PayrollDetail.id, PayrollTask.period, PayrollDetail.revision_no)
        .select_from(PayrollDetail)
        .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
        .where(
            PayrollTask.id == task_id,
            PayrollTask.status == TASK_LOCKED,
            PayrollDetail.status.in_((DETAIL_LOCKED, DETAIL_ADJUSTED)),
            current_payroll_detail(),
            PayrollDetail.period == PayrollTask.period,
            PayrollDetail.employee_id.in_(access.employee_ids()),
        )
    )
    if not access.unrestricted:
        stmt = stmt.where(~split_payroll_predicate())
    return stmt


async def list_payroll_reopen_employees(db: AsyncSession, principal: Principal, task_id: int,
                                       *, page: int, page_size: int) -> dict:
    """跨部门批次只列有权办理的员工，只读工号和名称供选择。"""
    locked = await _accessible_locked_details(db, principal, task_id)
    scope = locked.with_only_columns(PayrollDetail.employee_id, PayrollDetail.id.label('detail_id')).cte('reopen_scope')
    page_rows = (
        select(scope.c.employee_id, scope.c.detail_id, Employee.name.label('employee_name'), Employee.employee_no)
        .select_from(scope).join(Employee, Employee.id == scope.c.employee_id)
        .order_by(scope.c.employee_id, scope.c.detail_id).limit(page_size).offset((page - 1) * page_size)
        .subquery()
    )
    summary = select(func.count().label('total')).select_from(scope).subquery()
    rows = (await db.execute(select(page_rows, summary.c.total).select_from(summary)
        .outerjoin(page_rows, true()).order_by(page_rows.c.employee_id, page_rows.c.detail_id))).all()
    items = [dict(employee_id=row.employee_id, detail_id=row.detail_id, employee_name=row.employee_name,
                  employee_no=row.employee_no) for row in rows if row.employee_id is not None]
    return dict(items=items, total=rows[0].total, page=page, page_size=page_size)


async def preview_payroll_reopen(
    db: AsyncSession, principal: Principal, task_id: int, employee_ids: Collection[int],
) -> list[PayrollReopenEligibility]:
    """只列选中且能查看整份工资的员工。生效前须在员工行锁内重新核对。"""
    stmt = await _accessible_locked_details(db, principal, task_id)
    if not employee_ids:
        return []

    rows = (await db.execute(stmt.where(PayrollDetail.employee_id.in_(employee_ids))
                            .order_by(PayrollDetail.employee_id))).all()
    if not rows:
        # 不查无权员工的下月事实，也不区分不存在、无权或没有可选工资单。
        return []

    period = rows[0].period
    try:
        date.fromisoformat(f'{period}-01')
    except ValueError:
        return [PayrollReopenEligibility(row.employee_id, row.id, 'period_needs_review', row.revision_no)
                for row in rows]

    started = await employees_with_started_next_payroll_month(
        db, period, [row.employee_id for row in rows],
    )
    # 只查选中并有权处理的年薪员工，避免将其他月份的普通工资误判为已接续年薪。
    from app.models.annual_payment import AnnualPayrollRecord
    recorded = select(AnnualPayrollRecord.employee_id).where(
        AnnualPayrollRecord.period == period,
        AnnualPayrollRecord.employee_id.in_([row.employee_id for row in rows]))
    later = set((await db.scalars(select(AnnualPayrollRecord.employee_id).where(
        AnnualPayrollRecord.period > period, AnnualPayrollRecord.employee_id.in_(recorded)))).all())
    return [
        PayrollReopenEligibility(row.employee_id, row.id,
                                 'next_month_started' if row.employee_id in started else
                                 'annual_used_later' if row.employee_id in later else 'eligible', row.revision_no)
        for row in rows
    ]
