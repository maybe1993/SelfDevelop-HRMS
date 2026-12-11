"""既有工资的空依据、病假重复提交、追加核对和草稿删除。仅在服务器执行。"""
import pytest
from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollTask
from app.models.sick_leave_payroll_review import SickLeavePayrollReview
from app.services.attendance_freshness import lock_payroll_key
from app.services.sick_leave_payroll_review import SickLeavePayrollReviewConflict, latest_review, save_review
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401


@pytest.mark.asyncio
async def test_sick_leave_review_keeps_versions_and_legacy_null(payroll_transactions):
    case = payroll_transactions
    async with case.factory() as db:
        task = await db.get(PayrollTask, case.tids[0])
        await lock_payroll_key(db, task.idempotency_key)
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task.id))
        assert await db.scalar(select(PayrollDetail.sick_leave_pay_basis.is_(None))
                               .where(PayrollDetail.id == detail.id)) is True
        assert await latest_review(db, detail.id) is None
        row = dict(day='2026-11-10', attendance_ref='1' * 64, duration_mode='continuous',
                   duration_days='0.500000', duration_ref='合成原申请', already_paid='20.50',
                   paid_ref='合成工资明细 1', source_item_codes=['SICK_PAY', 'BASE'],
                   scheduled_minutes=480, sick_minutes=240)
        original = dict(detail_id=detail.id, quote_ref='2' * 64, reviewed_days=[row],
                        actor_id=case.aid, expected_version_id=None)
        first = await save_review(db, **original)
        assert first.version == 1 and first.reviewed_days == [row]
        assert (await save_review(db, **original)).id == first.id

        corrected = original | dict(reviewed_days=[row | dict(already_paid='21.50')], expected_version_id=first.id)
        second = await save_review(db, **corrected)
        assert second.version == 2 and second.id != first.id
        assert (await save_review(db, **corrected)).id == second.id
        assert first.reviewed_days == [row]
        assert (await latest_review(db, detail.id)).id == second.id
        with pytest.raises(SickLeavePayrollReviewConflict, match='新的核对版本'):
            await save_review(db, **original)
        assert (await latest_review(db, detail.id)).id == second.id

        detail.status = 'locked'
        with pytest.raises(SickLeavePayrollReviewConflict, match='有效草稿'):
            await save_review(db, **(corrected | dict(expected_version_id=second.id)))
        detail.status = 'draft'
        await db.delete(detail)
        await db.flush()
        assert (await db.scalars(select(SickLeavePayrollReview.id).where(
            SickLeavePayrollReview.detail_id == detail.id))).all() == []
