"""逐人重开工资时留存原调整单、工资条和银行代发文件记录。"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollAdjustment, PayrollDetail, PayslipIssue
from app.models.payroll_bank import PayrollBankExport, PayrollBankExportLine
from app.services.payroll_state import DETAIL_ADJUSTED, DETAIL_LOCKED


async def lock_payroll_reopen_original_records(
    db: AsyncSession, *, detail_id: int, employee_id: int, task_id: int,
) -> bool:
    """初步校验人员范围后，在员工锁和登录锁之间固定原单及工资条。"""
    detail = await db.scalar(select(PayrollDetail.id).where(
        PayrollDetail.id == detail_id,
        PayrollDetail.employee_id == employee_id,
        PayrollDetail.task_id == task_id,
        PayrollDetail.status.in_((DETAIL_LOCKED, DETAIL_ADJUSTED)),
    ).with_for_update())
    if detail is None:
        return False

    # 发工资条先锁原单，确认工资条先写发放记录，两者都在锁定当前登录前完成。
    await db.execute(select(PayslipIssue.id).where(
        PayslipIssue.detail_id == detail_id,
        PayslipIssue.employee_id == employee_id,
    ).order_by(PayslipIssue.id).with_for_update())
    return True


def _utc_timestamp(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value is not None else None


async def read_payroll_reopen_original_records(db: AsyncSession, original: PayrollDetail) -> dict:
    """复核当前权限后读回原单证据。调整金额只作记录，银行文件仅证明导出。"""
    adjustment, issue = PayrollAdjustment, PayslipIssue
    export, export_line = PayrollBankExport, PayrollBankExportLine
    adjustments = (await db.execute(select(
        adjustment.id, adjustment.adjust_type, adjustment.amount, adjustment.tax_effect, adjustment.reason,
        adjustment.status, adjustment.approval_instance_id, adjustment.created_at, adjustment.updated_at,
    ).where(adjustment.detail_id == original.id).order_by(adjustment.id))).all()
    payslip_issues = (await db.execute(select(
        issue.id, issue.issue_channel, issue.issued_at, issue.acknowledged, issue.created_at, issue.updated_at,
    ).where(issue.detail_id == original.id, issue.employee_id == original.employee_id).order_by(issue.id))).all()
    bank_export_lines = (await db.execute(select(
        export_line.export_id, export_line.account_version_id, export_line.employee_no,
        export_line.net_pay, export.created_by, export.created_at,
    ).select_from(export_line).join(export, export.id == export_line.export_id).where(
        export_line.detail_id == original.id, export.task_id == original.task_id,
    ).order_by(export_line.export_id))).all()

    return {
        "detail_id": original.id,
        "employee_id": original.employee_id,
        "task_id": original.task_id,
        "adjustments": [dict(
            id=row.id, adjust_type=row.adjust_type, amount=str(row.amount), tax_effect=str(row.tax_effect),
            reason=row.reason, status=row.status, approval_instance_id=row.approval_instance_id,
            created_at=_utc_timestamp(row.created_at), updated_at=_utc_timestamp(row.updated_at),
        ) for row in adjustments],
        "payslip_issues": [dict(
            id=row.id, issue_channel=row.issue_channel, issued_at=_utc_timestamp(row.issued_at),
            acknowledged=row.acknowledged, created_at=_utc_timestamp(row.created_at),
            updated_at=_utc_timestamp(row.updated_at),
        ) for row in payslip_issues],
        "bank_export_lines": [dict(
            export_id=row.export_id, account_version_id=row.account_version_id, employee_no=row.employee_no,
            net_pay=str(row.net_pay), created_by=row.created_by, created_at=_utc_timestamp(row.created_at),
        ) for row in bank_export_lines],
        "payment_confirmation": None,
    }
