"""正常试算的逐人工资月记录，使用隔离数据库和真实登录。"""

from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.payroll import PayrollDetail, PayrollMonthStart, PayrollTask
from app.models.system import Employee
from app.services import payroll_month_start
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


async def starts(db, employee_id):
    return set((await db.scalars(select(PayrollMonthStart.period).where(
        PayrollMonthStart.employee_id == employee_id,
    ))).all())


@pytest.mark.asyncio
async def test_trial_start_is_per_employee_and_month_across_schemes_and_task_deletion(payroll_transactions):
    sample = payroll_transactions
    trial = await sample.retrial(0)
    assert trial.status_code == 200, trial.text
    assert trial.json()['task_id'] == sample.tids[0]
    assert trial.json()['reused_task'] is True

    async with sample.factory.begin() as db:
        # 夹具已为同一员工用两个方案试算。空任务和其他员工没有试算明细。
        assert await starts(db, sample.eid) == {'2026-11'}
        other = Employee(employee_no=uuid4().hex, name='未试算演示员工', status='active')
        empty = PayrollTask(scheme_id=sample.schemes[0], period='2026-12', status='draft',
                            idempotency_key=uuid4().hex)
        db.add_all([other, empty])
        await db.flush()
        await payroll_month_start.record_payroll_month_starts(db, empty.id)
        employee_ids = [sample.eid, other.id]
        assert await payroll_month_start.employees_with_started_next_payroll_month(
            db, '2026-10', employee_ids,
        ) == {sample.eid}
        assert await payroll_month_start.employees_with_started_next_payroll_month(
            db, '2026-11', employee_ids,
        ) == set()

        await db.execute(delete(PayrollTask).where(PayrollTask.id.in_(sample.tids)))
        await db.delete(other)

    async with sample.factory() as db:
        assert await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id == sample.eid)) is None
        assert await starts(db, sample.eid) == {'2026-11'}
        assert await payroll_month_start.employees_with_started_next_payroll_month(
            db, '2026-10', [sample.eid],
        ) == {sample.eid}


@pytest.mark.asyncio
async def test_trial_failure_before_commit_rolls_back_result_and_month_start(payroll_transactions, monkeypatch):
    sample = payroll_transactions
    # 重置此隔离夹具为尚未试算，保留完整的考勤和工资方案。
    async with sample.factory.begin() as db:
        await db.execute(delete(PayrollTask).where(PayrollTask.id.in_(sample.tids)))
        await db.execute(delete(PayrollMonthStart).where(PayrollMonthStart.employee_id == sample.eid))

    original = payroll_month_start.record_payroll_month_starts

    async def fail_after_record(db, task_id):
        await original(db, task_id)
        assert await starts(db, sample.eid) == {'2026-11'}
        assert await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id == sample.eid))
        raise RuntimeError('隔离测试模拟提交前失败')

    with monkeypatch.context() as patch:
        patch.setattr(payroll_month_start, 'record_payroll_month_starts', fail_after_record)
        with pytest.raises(RuntimeError, match='隔离测试模拟提交前失败'):
            await sample.retrial(0)

    async with sample.factory() as db:
        assert await starts(db, sample.eid) == set()
        assert await db.scalar(select(PayrollTask.id).where(
            PayrollTask.scheme_id.in_(sample.schemes),
        )) is None
        assert await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id == sample.eid)) is None

    retry = await sample.retrial(0)
    assert retry.status_code == 200, retry.text
    async with sample.factory() as db:
        assert await starts(db, sample.eid) == {'2026-11'}
        assert await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id == sample.eid))


@pytest.mark.asyncio
async def test_started_january_is_the_next_month_for_december_only(payroll_transactions):
    sample = payroll_transactions
    async with sample.factory.begin() as db:
        january = PayrollTask(scheme_id=sample.schemes[0], period='2027-01', status='calculated',
                              idempotency_key=uuid4().hex)
        db.add(january)
        await db.flush()
        db.add(PayrollDetail(task_id=january.id, employee_id=sample.eid, period='2027-01'))
        await db.flush()
        await payroll_month_start.record_payroll_month_starts(db, january.id)
        assert await payroll_month_start.employees_with_started_next_payroll_month(
            db, '2026-12', [sample.eid],
        ) == {sample.eid}
        assert await payroll_month_start.employees_with_started_next_payroll_month(
            db, '2026-11', [sample.eid],
        ) == set()
        assert await payroll_month_start.employees_with_started_next_payroll_month(
            db, '9999-12', [sample.eid],
        ) == set()
