"""仅由明确配置的薪资项采用综合工时，锁定工资后绑定一次来源。"""
from sqlalchemy import select

from app.models.comprehensive_hours import ComprehensiveHoursSettlement as Settlement
from app.services.payroll_calc import PayrollRuleError, comprehensive_hours_item


async def pending(db, employee_id, month):
    return (await db.scalars(select(Settlement).where(Settlement.employee_id == employee_id,
        Settlement.salary_month == month, Settlement.salary_minutes > 0,
        Settlement.salary_detail_id.is_(None)).order_by(Settlement.id))).all()


def basis(rows, item):
    if not rows:
        return None
    if item is None:
        raise PayrollRuleError('本月有已确认转工资的综合工时，请由薪资专员配置相应收入项目后再试算。')
    return dict(version=1, salary_minutes=sum(row.salary_minutes for row in rows),
                item_code=item.code, formula=item.formula, sources=[
                    dict(id=row.id, minutes=row.salary_minutes, digest=row.source_digest) for row in rows])


def verify_amount(summary, reference):
    if reference is not None and not any(item.code == reference['item_code'] and item.amount > 0
                                        for item in summary.items):
        raise PayrollRuleError('本期已确认综合工时对应的薪资项目未产生正的收入，请核对公式。')


async def consume(db, detail, items):
    rows = await pending(db, detail.employee_id, detail.period)
    proof = basis(rows, comprehensive_hours_item(items)) if rows else None
    if detail.comprehensive_hours_basis != proof:
        raise PayrollRuleError('综合工时来源或薪资公式已变化，请重新试算，避免重复结清。')
    for row in rows:
        row.salary_detail_id = detail.id


REOPEN_REVIEW = '综合工时结清记录与原工资不一致。请核对员工、工资月份、结清分钟和工资项目后再重算。'


async def reopen_basis(db, original, item):
    """只沿用这份工资实际领用的分钟，试算时不释放、不再次结清。"""
    from app.models.payroll import PayrollDetailItem

    rows = (await db.scalars(select(Settlement).where(Settlement.salary_detail_id == original.id)
        .order_by(Settlement.id).with_for_update().execution_options(populate_existing=True))).all()
    if any(row.employee_id != original.employee_id or row.salary_month != original.period
           or row.salary_minutes <= 0 or row.action != 'settle' or row.comp_debit_minutes != 0
           or row.carry_out_minutes < 0 or not row.source_digest
           or row.salary_minutes + row.comp_credit_minutes + row.carry_out_minutes != row.settlement_balance_minutes
           for row in rows):
        raise PayrollRuleError(REOPEN_REVIEW)
    proof = basis(rows, item)
    if proof != original.comprehensive_hours_basis:
        raise PayrollRuleError(REOPEN_REVIEW)
    lines = (await db.scalars(select(PayrollDetailItem).where(
        PayrollDetailItem.detail_id == original.id,
        PayrollDetailItem.formula_used.contains('comprehensive_overtime_minutes', autoescape=True),
    ))).all()
    if proof is None:
        if any(line.amount != 0 for line in lines):
            raise PayrollRuleError(REOPEN_REVIEW)
        return None
    if (len(lines) != 1 or lines[0].item_code != item.code or lines[0].formula_used != item.formula
            or lines[0].item_type != 'income' or lines[0].amount <= 0):
        raise PayrollRuleError(REOPEN_REVIEW)
    return proof


async def transfer_relocked_hours(db, original, replacement):
    """只在新版工资锁定事务内转移原归属。两版工资分别留存依据。"""
    from sqlalchemy import update

    proof = replacement.comprehensive_hours_basis
    if proof is None:
        return
    if (proof != original.comprehensive_hours_basis or replacement.original_detail_id != original.id
            or replacement.employee_id != original.employee_id or replacement.period != original.period):
        raise PayrollRuleError(REOPEN_REVIEW)
    for source in proof['sources']:
        updated = await db.scalar(update(Settlement).where(
            Settlement.id == source['id'], Settlement.employee_id == original.employee_id,
            Settlement.salary_month == original.period, Settlement.salary_detail_id == original.id,
            Settlement.salary_minutes == source['minutes'], Settlement.source_digest == source['digest'],
        ).values(salary_detail_id=replacement.id).returning(Settlement.id))
        if updated != source['id']:
            raise PayrollRuleError(REOPEN_REVIEW)
