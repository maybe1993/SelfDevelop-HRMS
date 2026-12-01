"""年度工资来源与扣款分配；工资接口须在同一事务中采用结果。"""
import calendar
from datetime import date, timedelta
from decimal import Decimal, localcontext
from app.core.employment_dates import employment_day
from app.services.payroll_employment import last_pay_day
from app.services.annual_payment_math import allocate_annual_amount, _money, _number


class AnnualPaymentError(ValueError):
    pass


def _amount(value, label):
    if value is None:
        raise AnnualPaymentError(f'{label}未填写，请先核对薪资档案')
    try:
        return _number(value, label)
    except ValueError as exc:
        raise AnnualPaymentError(str(exc)) from None


def year_entitlement(employee, profiles, year):
    """按在职日期和实际生效档案分段。最后计薪日含当天；旧档案仍按原离职日计入。

    未离职时以已知档案推算至年末；后来调薪须重新核对计划，不改已锁定工资。
    月薪优先的时段不重复产生年度款。相同生效日期沿用编号较大的档案。
    """
    if type(year) is not int or not 1900 <= year <= 9998:
        raise AnnualPaymentError('请选择有效的发放年份')
    if not employee.hire_date or (employee.status == 'left' and not employee.leave_date):
        raise AnnualPaymentError('任职日期不完整，请先补齐入职和离职日期')
    hire = employment_day(employee.hire_date)
    try: leave = last_pay_day(employee)
    except ValueError as exc: raise AnnualPaymentError(str(exc)) from None
    work = employment_day(employee.leave_date) if employee.leave_date else None
    if work and work < hire:
        raise AnnualPaymentError('离职日期早于入职日期，请先核对档案')
    start = max(hire, date(year, 1, 1))
    end = min(leave, date(year, 12, 31)) + timedelta(days=1) if leave else date(year + 1, 1, 1)
    active = sorted((p for p in profiles if p.status == 'active'), key=lambda p: (p.effective_from, p.id))
    annual_total, regular_total = Decimal(0), Decimal(0)
    monthly = {month: {'annual': Decimal(0), 'regular': Decimal(0)} for month in range(1, 13)}
    sources = []
    current, index = None, 0
    day = start
    with localcontext() as context:
        context.prec = 40
        while day < end:
            while index < len(active) and active[index].effective_from <= day:
                current = active[index]; index += 1
            if current is None:
                raise AnnualPaymentError('在职日期内有缺少薪资档案的时段，请先补齐后再核对年度发放')
            if current.currency != 'CNY':
                raise AnnualPaymentError('本次年度发放只支持人民币，请先核对薪资币种')
            salary = _amount(current.monthly_salary, '月薪') if current.monthly_salary is not None else Decimal(0)
            if salary > 0 or (current.monthly_salary is not None and current.annual_salary is None):
                annual, ratio = Decimal(0), Decimal(0)
                mode = 'monthly_priority'
            else:
                annual = _amount(current.annual_salary, '年薪')
                mode = current.annual_payout_mode
                if mode == 'monthly': ratio = Decimal(1)
                elif mode == 'quarterly': ratio = Decimal(0)
                elif mode == 'bimonthly':
                    ratio = _amount(current.monthly_payout_ratio if current.monthly_payout_ratio is not None else Decimal(1), '月发比例')
                    if ratio > 1: raise AnnualPaymentError('月发比例不能超过100%')
                else: raise AnnualPaymentError('年薪发放方式无法核对，请先核对档案')
            daily = annual / Decimal(12) / Decimal(calendar.monthrange(year, day.month)[1])
            annual_total += daily; regular_total += daily * ratio
            monthly[day.month]['annual'] += daily; monthly[day.month]['regular'] += daily * ratio
            if sources and sources[-1]['profile_id'] == current.id:
                sources[-1]['end_exclusive'] = (day + timedelta(days=1)).isoformat()
            else:
                sources.append(dict(profile_id=current.id, start=day.isoformat(), end_exclusive=(day + timedelta(days=1)).isoformat(), annual_salary=str(annual), monthly_ratio=str(ratio), payout_mode=mode))
            day += timedelta(days=1)
        total, regular = _money(annual_total), _money(regular_total)
        return dict(year=year, annual_total=total, regular_total=regular, concentrated_total=total-regular,
                    months={m: {k: _money(v) for k, v in values.items()} for m, values in monthly.items()}, sources=sources)


def scheduled_amount(total, month_ratios, month, paid, *, leaving_month=None):
    """只在配置月发放；离职月份结清。新计划以累计应发减已锁定款核对。"""
    _amount(total, '年度集中发放总额'); _amount(paid, '已采用年度款')
    if type(month) is not int or not 1 <= month <= 12:
        raise AnnualPaymentError('发放月份无效')
    if leaving_month is not None and (type(leaving_month) is not int or not 1 <= leaving_month <= 12):
        raise AnnualPaymentError('离职月份无效')
    if paid > total:
        raise AnnualPaymentError('已发年度款超过重新核定金额，请通过调整处理，原工资保留')
    try:
        allocation = allocate_annual_amount(total, month_ratios)
    except ValueError as exc:
        raise AnnualPaymentError(str(exc)) from None
    if leaving_month is not None and month >= leaving_month:
        return total - paid
    if month not in allocation:
        if month > max(allocation) and paid < total:
            raise AnnualPaymentError('未发年度款的配置月份已过去，请另存计划安排剩余月份')
        return Decimal('0.00')
    target = sum((v for m, v in allocation.items() if m <= month), Decimal(0))
    return max(Decimal('0.00'), target - paid)


def settle_deductions(available_pay, incurred, prior_carry):
    """考勤扣款先处理原待扣款，不足部分保留到下次，不生成负数工资。

    available_pay必须由工资方案扣除其他本期项目后给出；这里不推定税费。
    """
    for value, label in [(available_pay, '本期可扣工资'), (incurred, '本期考勤扣款'), (prior_carry, '以前待扣款')]:
        _amount(value, label)
        if value != _money(value): raise AnnualPaymentError(f'{label}须先核对到分')
    prior_applied = min(available_pay, prior_carry)
    current_applied = min(available_pay - prior_applied, incurred)
    applied = prior_applied + current_applied
    return dict(applied=applied, prior_applied=prior_applied, current_applied=current_applied,
                carry=prior_carry+incurred-applied, remaining_pay=available_pay-applied)
