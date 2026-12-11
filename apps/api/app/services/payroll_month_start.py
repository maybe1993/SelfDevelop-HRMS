"""记录员工工资月首次试算，为逐人重开提供次月判断依据。"""

from collections.abc import Collection
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail, PayrollMonthStart
from app.services.payroll_inputs import period_bounds


async def record_payroll_month_starts(db: AsyncSession, task_id: int) -> None:
    """调用方持有员工行锁，与本任务的已计算工资明细一起提交。"""
    details = select(PayrollDetail.employee_id, PayrollDetail.period).where(PayrollDetail.task_id == task_id)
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
