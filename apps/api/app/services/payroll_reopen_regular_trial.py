"""普通月薪修订试算，仅供已授权的内部算薪流程传入核对后的规则及来源。"""
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask
from app.services import payroll_reopen_tax as sealed
from app.services.absence_payroll import apply_taxable, configuration, prepare
from app.services.attendance_freshness import lock_employees
from app.services.payroll_calc import PayrollRuleError, PayrollSummary, SalaryItem, piecework_item, run_payroll
from app.services.payroll_reopen_tax_projection import PayrollTaxProjection, project_payroll_reopen_tax
from app.services.payroll_tax_settlement import BALANCES, money_text
from app.services.sick_leave_pay import SickLeavePayConfigError
from app.services.sick_leave_payroll_flow import difference, needs_original_sick_review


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


async def _keep_piecework(db, original, items, fields, restored, approved):
    """只沿用原工资已核对的计件收入。补录和改价仍走工资调整。"""
    item = piecework_item(items)
    old_lines = (await db.scalars(select(PayrollDetailItem).where(
        PayrollDetailItem.detail_id == original.id,
        func.btrim(PayrollDetailItem.formula_used, ' \t\n\r') == 'piecework_pay',
    ).execution_options(populate_existing=True))).all()
    inputs = [fields] if restored is None else [fields, restored]
    if item is None and not old_lines and original.piecework_payroll_basis is None and approved is None:
        if all(Decimal(str(values.get('piecework_pay', 0))) == 0 for values in inputs):
            return
    elif (item is not None and isinstance(approved, dict) and approved == original.piecework_payroll_basis
          and approved.get('employee_id') == original.employee_id and approved.get('period') == original.period
          and len(old_lines) == 1 and old_lines[0].item_code == item.code and old_lines[0].item_type == 'income'):
        amount = Decimal(approved['amount'])
        if old_lines[0].amount == amount and all(Decimal(str(values['piecework_pay'])) == amount for values in inputs):
            return
    raise RegularTrialError('计件项目、金额或审核记录与原工资不一致。请核对原记录，补录或更正计件工资请办工资调整。')


async def trial_regular_payroll_reopen(
    db: AsyncSession, *, original_detail_id: int, employee_id: int, period: str,
    items: list[SalaryItem], fields: dict, attendance_snapshot: dict,
    restored_fields: dict | None, annual_context: dict | None,
    approved_piecework: dict | None = None, confirmed_hours: dict | None = None, sick_review: dict | None = None,
    annual_normal: dict | None = None,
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
            if sick_review is None and await needs_original_sick_review(db, original):
                raise RegularTrialError('原工资采用过病假记录，请先由薪资专员核对病假工资。')
        except SickLeavePayConfigError as exc:
            raise RegularTrialError(str(exc)) from None
        adjustment = difference(sick_review['basis']) if sick_review else Decimal(0)
        if any(Decimal(str(row.get('sick_leave_adjustment', 0))) != adjustment
               for row in (fields, restored_fields) if row is not None):
            raise RegularTrialError('病假工资与核定的差额不一致，请重新核对。')
        special_fields = ('annual_payment', 'annual_prior_repayment', 'annual_overpayment_repayment',
                          'annual_recovery_refund', 'annual_monthly_basis')
        has_annual = original.annual_payroll_basis is not None
        if (has_annual != (annual_context is not None) or has_annual != (annual_normal is not None)
                or (not has_annual and any(Decimal(str(fields.get(key, 0))) != 0 for key in special_fields))):
            raise RegularTrialError('本次工资需单独核对年度款或病假来源。')
        try:
            from app.services.comprehensive_hours_payroll import REOPEN_REVIEW, verify_amount
            minutes = confirmed_hours['salary_minutes'] if confirmed_hours else 0
            if confirmed_hours != original.comprehensive_hours_basis or any(
                Decimal(str(values.get('comprehensive_overtime_minutes', 0))) != minutes
                for values in (fields, restored_fields) if values is not None
            ):
                raise RegularTrialError(REOPEN_REVIEW)
            await _keep_piecework(db, original, items, fields, restored_fields, approved_piecework)
            if has_annual:
                from app.services.payroll_reopen_annual import project_annual
                from app.services.annual_payment_projection import AnnualPaymentError
                try:
                    result = await project_annual(db, original, items, fields, restored_fields,
                                                  attendance_snapshot, annual_normal, annual_context)
                except AnnualPaymentError as exc:
                    raise RegularTrialError(str(exc)) from None
            else:
                result = await _calculate(db, original, items, fields, attendance_snapshot, restored_fields)
            if sick_review is not None:
                basis = sick_review['basis']
                if basis is not None:
                    lines = [line for line in result.summary.items if line.code == basis['quote']['item_code']]
                    if len(lines) != 1 or lines[0].item_type != 'income' or lines[0].amount != adjustment:
                        raise RegularTrialError('病假工资差额与工资项目不一致，请重新核对。')
                result.calculation_basis['sick_leave'] = deepcopy(sick_review)
            if confirmed_hours is not None:
                verify_amount(result.summary, confirmed_hours)
                result.draft.comprehensive_hours_basis = deepcopy(confirmed_hours)
                result.calculation_basis['comprehensive_hours'] = deepcopy(confirmed_hours)
            if approved_piecework is not None:
                # 试算、保存、锁定都核对同一份审核依据，包括金额为零的记录。
                result.draft.piecework_payroll_basis = deepcopy(approved_piecework)
                result.calculation_basis['piecework'] = deepcopy(approved_piecework)
            return result
        except RegularTrialError:
            raise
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
