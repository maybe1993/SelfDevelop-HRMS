"""把年度多发差额对应到原工资月份；调用方须先核对原工资签名及完整性。"""
from decimal import Decimal
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_recovery_core import candidate, money, _text, _period, _source


def candidates(employee_id, year, annual_entitlement, annual_paid, source_revision, locked_sources, *, include_zero=False):
    # 先核对整体参数，零差额也不能掩盖来源缺失或类型错误。
    if type(employee_id) is not int or employee_id <= 0 or type(year) is not int or not 1900 <= year <= 9998:
        raise AnnualPaymentError('员工或年度无效，请重新选择')
    earned = money(annual_entitlement, '年度应发'); paid = money(annual_paid, '原年度已发')
    _source(source_revision)
    if not isinstance(locked_sources, list):
        raise AnnualPaymentError('原年度款明细未读完整，请核对原工资')
    checked = []; seen = set(); periods = set()
    for value in locked_sources:
        if not isinstance(value, dict) or set(value) != {'source_id', 'period', 'amount'}:
            raise AnnualPaymentError('原年度款明细未读完整，请核对原工资')
        key = _text(value['source_id'], '原工资来源', 128); period = _period(value['period'])
        amount = money(value['amount'], '原月份年度款')
        if key in seen or period in periods or int(period[:4]) != year:
            raise AnnualPaymentError('原年度款明细有重复月份、来源或年度不一致，请先核对')
        seen.add(key); periods.add(period)
        checked.append(dict(source_id=key, period=period, amount=amount))
    if sum((r['amount'] for r in checked), Decimal(0)) != paid:
        raise AnnualPaymentError('原年度已发合计与逐月明细不一致，请先补齐依据，不能按0登记')
    remaining_earned = earned; result = []
    for row in sorted(checked, key=lambda r: (r['period'], r['source_id'])):
        covered = min(remaining_earned, row['amount']); remaining_earned -= covered
        overpayment = row['amount'] - covered
        if overpayment > 0:
            result.append(candidate(employee_id, year, annual_entitlement, annual_paid, source_revision,
                source_id=row['source_id'], source_overpayment=format(overpayment, '.2f'), original_period=row['period']))
        elif include_zero:
            result.append(dict(employee_id=employee_id,year=year,annual_entitlement=format(earned,'.2f'),
                annual_paid=format(paid,'.2f'),gross_overpayment=format(max(Decimal(0),paid-earned),'.2f'),
                source_revision=source_revision,source_id=row['source_id'],source_overpayment='0.00',original_period=row['period']))
    assert sum((Decimal(row['source_overpayment']) for row in result), Decimal(0)) == max(Decimal(0), paid-earned)
    return result
