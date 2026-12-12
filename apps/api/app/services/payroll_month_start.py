"""记录员工首次试算，并核对相邻工资月的重开状态。"""

from collections.abc import Collection
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail, PayrollMonthStart, PayrollTask
from app.models.payroll_reopen import PayrollReopenRevision
from app.services.payroll_current_detail import current_payroll_detail
from app.services.payroll_inputs import period_bounds
from app.services.payroll_state import DETAIL_ADJUSTED, DETAIL_LOCKED, TASK_LOCKED


async def record_payroll_month_starts(db: AsyncSession, task_id: int) -> None:
    """调用方持有员工行锁，与本任务的已计算工资明细一起提交。"""
    details = select(PayrollDetail.employee_id, PayrollDetail.period).where(
        PayrollDetail.task_id == task_id, current_payroll_detail(),
    )
    stmt = insert(PayrollMonthStart).from_select(['employee_id', 'period'], details)
    await db.execute(stmt.on_conflict_do_nothing(index_elements=[
        PayrollMonthStart.employee_id, PayrollMonthStart.period,
    ]))


async def employees_with_started_next_payroll_month(
    db: AsyncSession, period: str, employee_ids: Collection[int],
) -> set[int]:
    """按自然工资月查询。办理重开时须先持有这些员工的行锁。"""
    if not employee_ids:
        return set()
    _, end = period_bounds(period)
    if end == date.max:
        return set()
    next_period = (end + timedelta(days=1)).isoformat()[:7]
    stmt = select(PayrollMonthStart.employee_id).where(
        PayrollMonthStart.period == next_period,
        PayrollMonthStart.employee_id.in_(employee_ids),
    )
    return set((await db.scalars(stmt)).all())


async def employees_with_previous_payroll_reopen(
    db: AsyncSession, period_start: date, employee_ids: Collection[int], *, review_status: str | tuple[str, ...],
) -> set[int]:
    """上一个自然工资月指定重开状态的员工。调用方须持有这些员工的行锁。"""
    if not employee_ids or period_start == date.min:
        return set()

    previous_period = (period_start - timedelta(days=1)).isoformat()[:7]
    stmt = (
        select(PayrollDetail.employee_id)
        .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
        .join(PayrollReopenRevision, PayrollReopenRevision.original_detail_id == PayrollDetail.id)
        .where(
            PayrollDetail.employee_id.in_(employee_ids),
            PayrollDetail.period == previous_period,
            PayrollTask.period == previous_period,
            PayrollTask.status == TASK_LOCKED,
            PayrollDetail.status.in_((DETAIL_LOCKED, DETAIL_ADJUSTED)),
            PayrollReopenRevision.review_status.in_(
                (review_status,) if isinstance(review_status, str) else review_status),
        )
    )
    return set((await db.scalars(stmt)).all())
