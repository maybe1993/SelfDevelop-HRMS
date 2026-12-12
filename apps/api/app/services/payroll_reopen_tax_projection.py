"""在内存重放一次工资修订的本税年个税，调用方须已获准查阅和办理原明细。"""
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail
from app.services import payroll_reopen_tax as sealed
from app.services.payroll_attendance_periods import attendance_windows
from app.services.payroll_employment import attendance_detail_status
from app.services.payroll_tax_settlement import BALANCES, digest


class PayrollTaxProjectionError(ValueError):
    """缺少可核对的原件时不返回部分工资或税务结果。"""

    status = 'manual_review'


@dataclass(frozen=True)
class ProjectedTaxMonth:
    original_detail_id: int
    period: str
    original_tax: Decimal
    projected_tax: Decimal
    original_tax_ref: str
    original_opening: dict[str, Decimal]
    original_after: dict[str, Decimal]
    projected_opening: dict[str, Decimal]
    projected_after: dict[str, Decimal]

    @property
    def difference(self) -> Decimal:
        return self.projected_tax - self.original_tax


@dataclass(frozen=True)
class PayrollTaxProjection:
    months: tuple[ProjectedTaxMonth, ...]
    final_balances: dict[str, Decimal]
    current_ledger: sealed.TaxLedgerCheckpoint
    sealed_year_entries: tuple[dict, ...]


async def _replacement_basis(db: AsyncSession, draft: PayrollDetail, original: PayrollDetail) -> PayrollDetail:
    if (not isinstance(draft, PayrollDetail) or draft.status != 'draft' or draft.original_detail_id != original.id
            or draft.id == original.id or draft.employee_id != original.employee_id
            or draft.period != original.period or draft.task_id != original.task_id):
        raise ValueError('修订归属不一致')

    if original.annual_payroll_basis is not None and draft.annual_payroll_basis is None:
        raise ValueError('修订缺少原工资项目的扣减复核依据')
    if not isinstance(draft.attendance_snapshot, dict):
        raise ValueError('修订工资依据不完整')
    if original.absence_payroll_basis is not None and draft.absence_payroll_basis is None:
        # 原单有旷工时，必须核对本次完整考勤才能去掉旷工计税扣减。
        window = (await attendance_windows(db, [original.employee_id], original.period))[original.employee_id]
        issue = await attendance_detail_status(db, draft, window.start, window.end, require_no_absence=True)
        if issue:
            raise ValueError(issue)
    if draft.tax_snapshot is not None:
        if (not isinstance(draft.tax_snapshot, dict)
                or sealed._integer(draft.tax_snapshot['employee_id'], 1) != original.employee_id
                or draft.tax_snapshot['period'] != original.period):
            raise ValueError('修订计税依据的员工或月份不一致')

    # 新工资的税前扣减由本次算薪依据确定。任职月份及政策采用原工资的封存版本。
    # 新建未关联会话的对象，避免覆盖草稿快照或修改原工资。
    snapshot = {'employment': original.tax_snapshot['employment']}
    for key in ('annual_wage_adjustment', 'absence_wage_adjustment'):
        if draft.tax_snapshot is not None and key in draft.tax_snapshot:
            snapshot[key] = draft.tax_snapshot[key]
    return PayrollDetail(employee_id=draft.employee_id, period=draft.period,
        gross_pay=draft.gross_pay, taxable_income=draft.taxable_income,
        si_employee=draft.si_employee, hf_employee=draft.hf_employee, tax=draft.tax,
        attendance_snapshot=draft.attendance_snapshot, absence_payroll_basis=draft.absence_payroll_basis,
        annual_payroll_basis=draft.annual_payroll_basis, tax_snapshot=snapshot)


async def project_payroll_reopen_tax(
    db: AsyncSession, original_detail_id: int, draft: PayrollDetail,
) -> PayrollTaxProjection:
    """接收同一原任务的修订草稿，只读计算。调用方管理授权、事务和最终过账。"""
    try:
        with db.no_autoflush:
            return await _project(db, original_detail_id, draft)
    except (AttributeError, *sealed._INVALID_EVIDENCE):
        raise PayrollTaxProjectionError('修订工资或封存个税资料无法核对，请复核原单。') from None


async def _project(db, original_detail_id, draft):
    sealed._integer(original_detail_id, 1)
    checked = await sealed.check_payroll_reopen_tax(db, original_detail_id)
    if checked.status == 'manual_review' or checked.current_ledger is None:
        raise ValueError('原个税资料无法核对')
    original = await db.get(PayrollDetail, original_detail_id, populate_existing=True)
    replacement = await _replacement_basis(db, draft, original)
    year = sealed._month(original.period).year
    sealed_year_entries = checked.generation_entries or await sealed.legacy_tax_year_entries(
        db, original.employee_id, year, checked.current_ledger)
    start = [entry['effective_detail_id'] for entry in sealed_year_entries].index(original_detail_id)
    rows = [original]
    for entry in sealed_year_entries[start + 1:]:
        rows.append(await db.get(PayrollDetail, entry['effective_detail_id'], populate_existing=True))
    balances = sealed._balances(sealed_year_entries[start]['opening'])
    months = []
    for row in rows:
        inputs, policy = await sealed._sealed_tax_settings(db, row, sealed._month(row.period))
        basis = replacement if row.id == original_detail_id else row
        projected = sealed._rebuild_tax(basis, year, balances, inputs, policy)
        after = {key: getattr(projected.ledger_after, key) for key in BALANCES}
        months.append(ProjectedTaxMonth(
            original_detail_id=row.id, period=row.period, original_tax=row.tax, projected_tax=projected.month_tax,
            original_tax_ref=digest(row.tax_snapshot), original_opening=sealed._balances(row.tax_snapshot['opening']),
            original_after=sealed._balances(row.tax_snapshot['after']), projected_opening=balances,
            projected_after=after,
        ))
        balances = after
    return PayrollTaxProjection(tuple(months), balances, checked.current_ledger, tuple(sealed_year_entries))
