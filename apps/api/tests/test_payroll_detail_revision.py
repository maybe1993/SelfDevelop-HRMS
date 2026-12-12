"""在服务器用合成工资核对逐人版本归属和原明细保护。"""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.payroll import PayrollAdjustment, PayslipIssue, PayrollCurrentDetail, PayrollDetail, PayrollDetailItem, PayrollTask
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_transactions import accounts, payroll_transactions


@pytest.mark.asyncio
async def test_current_detail_picks_one_employee_version_and_preserves_original(payroll_transactions):
    sample = payroll_transactions
    task_id = sample.tids[0]
    original = await _lock(sample, task_id)
    path = f"/api/v1/payroll/tasks/{task_id}"
    initial = await sample.a.get(path + "/details")
    assert initial.status_code == 200 and initial.json()["total"] == 1
    assert [row["id"] for row in initial.json()["items"]] == [original.id]

    async with sample.factory.begin() as db:
        head = await db.get(PayrollCurrentDetail, (task_id, sample.eid))
        assert head.detail_id == original.id and original.revision_no == 1
        other_task_detail = await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == sample.tids[1], PayrollDetail.employee_id == sample.eid,
        ))
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                head.detail_id = other_task_detail
                await db.flush()
        await db.refresh(head)
        assert head.detail_id == original.id
        original_items = (await db.execute(select(PayrollDetailItem.__table__).where(
            PayrollDetailItem.detail_id == original.id,
        ).order_by(PayrollDetailItem.id))).all()
        original_task = (await db.execute(select(PayrollTask.__table__).where(PayrollTask.id == task_id))).one()
        revised = PayrollDetail(
            task_id=task_id, employee_id=original.employee_id, period=original.period,
            original_detail_id=original.id, revision_no=2, status="locked",
            gross_pay=Decimal("1080"), tax=Decimal("80"), net_pay=Decimal("1000"),
        )
        db.add(revised)
        await db.flush()
        assert head.detail_id == original.id
        revised_id = revised.id

    unswitched = await sample.b.get(path + "/details")
    assert unswitched.status_code == 200 and unswitched.json() == initial.json()
    async with sample.factory.begin() as db:
        head = await db.get(PayrollCurrentDetail, (task_id, sample.eid))
        head.detail_id = revised_id

    response = await sample.b.get(path + "/details")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 1 and [row["id"] for row in data["items"]] == [revised_id]
    assert Decimal(data["items"][0]["net_pay"]) == 1000
    assert data["read_token"] != initial.json()["read_token"]
    tasks = await sample.b.get("/api/v1/payroll/tasks", params={"period": original.period})
    current = next(row for row in tasks.json() if row["id"] == task_id)
    assert current["employee_count"] == 1 and Decimal(current["total_net"]) == 1000
    explicit_old = await sample.b.get(f"/api/v1/payroll/details/{original.id}")
    assert explicit_old.status_code == 200 and Decimal(explicit_old.json()["net_pay"]) == original.net_pay
    export = await sample.b.post(path + "/bank-exports")
    assert export.status_code == 409 and export.json()["code"] == "BANK_PAYROLL_REVISED_TASK"
    issue = await sample.b.post(path + "/issue-payslips")
    assert issue.status_code == 409 and issue.json()["code"] == "PAYROLL_REVISED_TASK_ISSUE_REVIEW"

    old_path = f"/api/v1/payroll/details/{original.id}"
    stale_issue = await sample.b.post(old_path + "/payslip")
    stale_adjust = await sample.b.post(old_path + "/adjustments", json={
        "adjust_type": "supplement", "amount": "100", "reason": "合成旧页误操作",
    })
    for refused in (stale_issue, stale_adjust):
        assert refused.status_code == 409 and refused.json()["code"] == "PAYROLL_DETAIL_REPLACED"
    reader, login = await sample.login(is_admin=True)
    assert login.status_code == 200
    assert (await reader.get(old_path)).json() == explicit_old.json()
    async with sample.factory() as db:
        assert await db.scalar(select(PayslipIssue.id).where(PayslipIssue.detail_id == original.id)) is None
        assert await db.scalar(select(PayrollAdjustment.id).where(PayrollAdjustment.detail_id == original.id)) is None
        assert (await db.execute(select(PayrollDetailItem.__table__).where(
            PayrollDetailItem.detail_id == original.id,
        ).order_by(PayrollDetailItem.id))).all() == original_items
        assert (await db.execute(select(PayrollTask.__table__).where(PayrollTask.id == task_id))).one() == original_task
        assert (await db.get(PayrollDetail, original.id)).net_pay == original.net_pay
