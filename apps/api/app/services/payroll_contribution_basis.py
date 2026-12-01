"""同一工资月份的参保金额用于试算、草稿提示和锁定前复核。"""
from decimal import Decimal

from sqlalchemy import select

from app.models.payroll import SalaryItem
from app.services.insurance import InsuranceConfigError
from app.services.insurance_coverage import monthly_contributions
from app.services.expr import ExpressionError
from app.services.payroll_calc import collect_references

PERSONAL = ('si_employee', 'hf_employee')
OTHER = ('si_employer', 'hf_employer', 'si_base', 'hf_base')
CHANGED = '这个工资月份的社保或公积金办理记录、基数或金额已变化，请重新试算后再锁定。'


def payroll_amounts(contribution):
    return {name: Decimal(contribution[name]) for name in (*PERSONAL, *OTHER)}


def snapshot(period, contribution):
    return {
        'version': 1,
        'period': period,
        'changes': contribution['basis'],
        'amounts': {name: format(amount, '.2f') for name, amount in payroll_amounts(contribution).items()},
    }


async def review_message(db, task, details, end):
    if not details:
        return None
    try:
        contributions = await monthly_contributions(db, [detail.employee_id for detail in details], end)
    except InsuranceConfigError as exc:
        return f'{exc} 请补齐这个工资月份的参保资料，再重新试算。'
    old_nonzero = set()
    for detail in details:
        current = snapshot(task.period, contributions[detail.employee_id])
        amounts = current['amounts']
        if any(getattr(detail, name) != Decimal(amounts[name]) for name in PERSONAL):
            return CHANGED
        if detail.insurance_basis is not None:
            if detail.insurance_basis != current:
                return CHANGED
        elif current['changes'] is not None:
            return '这份旧试算没有记录本月已办理的社保或公积金变更，请重新试算后再锁定。'
        else:
            # 旧试算只带入个人缴费，单位金额和申报基数原先一律为零。
            old_nonzero.update(name for name in OTHER if Decimal(amounts[name]))
    if old_nonzero:
        formulas = await db.scalars(select(SalaryItem.formula).where(SalaryItem.scheme_id == task.scheme_id))
        try:
            if any(collect_references(formula) & old_nonzero for formula in formulas):
                return '这份旧试算的工资公式用到了单位缴费或申报基数，请重新试算后再锁定。'
        except ExpressionError:
            return '工资方案的公式需要核对，请核对后重新试算。'
    return None
