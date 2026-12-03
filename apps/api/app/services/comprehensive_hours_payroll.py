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
