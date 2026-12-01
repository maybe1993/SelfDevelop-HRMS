"""同一工资月份的参保金额用于试算、草稿提示和锁定前复核。"""
from decimal import Decimal

from sqlalchemy import select

from app.models.payroll import SalaryItem
from app.services.insurance import InsuranceConfigError
from app.services.insurance_coverage import amounts as contribution_amounts, coverage_data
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


async def review_messages(db, task, details, end):
    if not details:
        return {}
    coverage = await coverage_data(db, [detail.employee_id for detail in details], end)
    messages = {}
    old_nonzero = {}
    for detail in details:
        eid = detail.employee_id
        try:
            current = snapshot(task.period, contribution_amounts(coverage[eid]))
        except InsuranceConfigError as exc:
            messages[eid] = f'{exc} 请补齐这个工资月份的参保资料，再重新试算。'
            continue
        amounts = current['amounts']
        if any(getattr(detail, name) != Decimal(amounts[name]) for name in PERSONAL):
            messages[eid] = CHANGED
        elif detail.insurance_basis is not None:
            if detail.insurance_basis != current:
                messages[eid] = CHANGED
        elif current['changes'] is not None:
            messages[eid] = '这份旧试算没有记录本月已办理的社保或公积金变更，请重新试算后再锁定。'
        else:
            # 旧试算只带入个人缴费，单位金额和申报基数原先一律为零。
            nonzero = {name for name in OTHER if Decimal(amounts[name])}
            if nonzero:
                old_nonzero[eid] = nonzero
    if old_nonzero:
        formulas = await db.scalars(select(SalaryItem.formula).where(SalaryItem.scheme_id == task.scheme_id))
        try:
            refs = set().union(*(collect_references(formula) for formula in formulas))
        except ExpressionError:
            messages.update(dict.fromkeys(old_nonzero, '工资方案的公式需要核对，请核对后重新试算。'))
        else:
            for eid, names in old_nonzero.items():
                if refs & names:
                    messages[eid] = '这份旧试算的工资公式用到了单位缴费或申报基数，请重新试算后再锁定。'
    return messages


async def review_message(db, task, details, end):
    messages = await review_messages(db, task, details, end)
    return next(iter(messages.values()), None)
