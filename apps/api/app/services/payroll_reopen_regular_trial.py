"""普通月薪修订试算，仅供已授权的内部算薪流程传入核对后的规则及来源。"""
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail, PayrollTask
from app.services import payroll_reopen_tax as sealed
from app.services.absence_payroll import apply_taxable, configuration, prepare
from app.services.attendance_freshness import lock_employees
from app.services.payroll_calc import PayrollRuleError, PayrollSummary, SalaryItem, run_payroll
from app.services.payroll_reopen_tax_projection import PayrollTaxProjection, project_payroll_reopen_tax
from app.services.payroll_tax_settlement import BALANCES, money_text
from app.services.sick_leave_pay import SickLeavePayConfigError
from app.services.sick_leave_payroll_flow import needs_original_sick_review


class RegularTrialError(ValueError):
    status = 'manual_review'


@dataclass(frozen=True)
class RegularReopenTrial:
    draft: PayrollDetail
    summary: PayrollSummary
    tax_projection: PayrollTaxProjection
    calculation_basis: dict
    original_net_pay: Decimal

    @property
    def net_difference(self) -> Decimal:
        """仅比较两版工资单实发，不含原单调整、付款及待扣回处理。"""
        return self.summary.net_pay - self.original_net_pay


async def trial_regular_payroll_reopen(
    db: AsyncSession, *, original_detail_id: int, employee_id: int, period: str,
    items: list[SalaryItem], fields: dict, attendance_snapshot: dict,
    restored_fields: dict | None, annual_context: dict | None,
) -> RegularReopenTrial:
    """调用方承担授权、来源锁及来源准备。本函数只返回未加入会话的修订结果。"""
    with db.no_autoflush:
        if (type(employee_id) is not int or employee_id <= 0
                or type(original_detail_id) is not int or original_detail_id <= 0):
            raise RegularTrialError('请核对原工资明细和员工。')
        await lock_employees(db, [employee_id], no_key=True)
        original = await db.scalar(select(PayrollDetail).join(PayrollTask).where(
            PayrollDetail.id == original_detail_id, PayrollDetail.employee_id == employee_id,
            PayrollDetail.period == period, PayrollTask.period == period,
            PayrollDetail.status.in_(('locked', 'adjusted')), PayrollTask.status == 'locked',
        ).execution_options(populate_existing=True))
        if original is None:
            raise RegularTrialError('请核对原锁定工资的员工、月份及明细。')
        try:
            if await needs_original_sick_review(db, original):
                raise RegularTrialError('原工资采用过病假记录，请先由薪资专员核对病假工资。')
        except SickLeavePayConfigError as exc:
            raise RegularTrialError(str(exc)) from None
        special_fields = ('annual_payment', 'annual_prior_repayment', 'annual_overpayment_repayment',
                          'annual_recovery_refund', 'annual_monthly_basis', 'sick_leave_adjustment',
                          'piecework_pay', 'comprehensive_overtime_minutes')
        if (annual_context is not None or original.annual_payroll_basis is not None
                or original.piecework_payroll_basis is not None
                or original.comprehensive_hours_basis is not None
                or any(Decimal(str(fields.get(key, 0))) != 0 for key in special_fields)):
            raise RegularTrialError('本次工资需单独核对年度款、病假、计件或综合工时来源。')
        try:
            return await _calculate(db, original, items, fields, attendance_snapshot, restored_fields)
        except (KeyError, TypeError, ValueError, ArithmeticError, PayrollRuleError) as exc:
            raise RegularTrialError('工资公式、考勤扣减或封存个税资料需要核对。') from exc


async def _calculate(db, original, items, fields, attendance, restored):
    if not items or not isinstance(attendance, dict) or not attendance.get('digest'):
        raise ValueError('缺少已核对的工资方案或考勤依据')
    minutes = (attendance.get('closing_attendance') or {}).get('absent_minutes', 0)
    if not isinstance(original.tax_snapshot, dict):
        raise ValueError('原单缺少封存税务依据')
    if Decimal(str(fields.get('absent_minutes', 0))) != minutes:
        raise ValueError('试算字段与核定旷工分钟不一致')
    if minutes and restored is None:
        raise ValueError('缺少核定旷工的还原试算依据')
    absence = prepare(items, fields, restored, attendance)
    before_tax = apply_taxable(run_payroll(items, fields), absence)

    snapshot = deepcopy(original.tax_snapshot)
    snapshot.pop('absence_wage_adjustment', None)
    if absence is not None:
        reduction = Decimal(absence['result']['tax_income_reduction'])
        snapshot['absence_wage_adjustment'] = {
            'amount': money_text(reduction), 'payroll_gross': money_text(before_tax.gross_pay),
            'tax_income': money_text(before_tax.gross_pay - reduction),
            'absent_minutes': absence['absent_minutes'],
        }
    draft = PayrollDetail(original_detail_id=original.id, task_id=original.task_id, status='draft',
        employee_id=original.employee_id, period=original.period, attendance_snapshot=deepcopy(attendance),
        absence_payroll_basis=absence, gross_pay=before_tax.gross_pay, taxable_income=before_tax.taxable_income,
        si_employee=before_tax.si_employee, hf_employee=before_tax.hf_employee, tax_snapshot=snapshot)
    projection = await project_payroll_reopen_tax(db, original.id, draft)
    month_tax = projection.months[0].projected_tax
    summary = apply_taxable(run_payroll(items, fields, tax=month_tax), absence)
    if summary.net_pay < 0:
        raise ValueError('普通工资不足以承担本期扣款和个税')

    # 保留本期有效的封存依据，更新本期的新结果；隔月差额另随 projection 返回。
    month = sealed._month(original.period)
    inputs, policy = await sealed._sealed_tax_settings(db, original, month)
    entry = next(e for e in projection.sealed_year_entries if e['effective_detail_id'] == original.id)
    if 'history_version' in projection.current_ledger.basis:
        snapshot['opening'] = {**entry['opening'], 'months_paid': entry['opening_months_paid']}
        snapshot['ledger_before'] = dict(id=projection.current_ledger.id, version=projection.current_ledger.version,
            basis=projection.current_ledger.basis, months_paid=projection.current_ledger.months_paid,
            values={key: money_text(value) for key, value in projection.current_ledger.values.items()})
    tax = sealed._rebuild_tax(draft, month.year, projection.months[0].projected_opening, inputs, policy)
    if tax.month_tax != summary.tax:
        raise ValueError('封存个税依据发生变化')
    snapshot.update(month_tax=money_text(tax.month_tax),
                    explanation={key: money_text(value) for key, value in tax.to_dict().items()},
                    after={key: money_text(getattr(tax.ledger_after, key)) for key in BALANCES})
    draft.tax = summary.tax
    draft.net_pay = summary.net_pay
    calculation_basis = dict(items=configuration(items), fields={key: str(value) for key, value in fields.items()},
                             restored_fields={key: str(value) for key, value in restored.items()} if restored else None)
    return RegularReopenTrial(draft, summary, projection, calculation_basis, original.net_pay)
