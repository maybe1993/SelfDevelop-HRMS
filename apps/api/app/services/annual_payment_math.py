"""年度发放的独立计算；尚未接入工资试算、锁定或实际发放。

区间均为左闭右开，由调用方按人事生效规则给出，不猜测离职日。
比例用0至1的小数；金额计算只接受Decimal，避免浮点误差。
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext

CENT = Decimal("0.01")
ONE = Decimal("1")
TWELVE = Decimal("12")


@dataclass(frozen=True)
class AnnualSalarySegment:
    start: date
    end_exclusive: date
    annual_salary: Decimal


def _number(value: Decimal, label: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"{label}须填写有效的非负数")
    if value > Decimal("999999999999.99"):
        raise ValueError(f"{label}超出可计算范围")
    return value


def _year(year: int) -> None:
    if type(year) is not int or not 1 <= year <= 9998:
        raise ValueError("请选择有效年份")


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def earned_annual_amount(year: int, segments: list[AnnualSalarySegment]) -> Decimal:
    """按实际在职区间和生效年薪，逐月分段后汇总并保留到分。

    未提供的日期不推定在职，调用方必须先核对人事与薪资资料完整。
    重叠区间拒绝；相邻区间允许；跨年只取所选年份。
    """
    _year(year)
    ordered = sorted(segments, key=lambda s: s.start)
    previous_end = None
    for segment in ordered:
        if type(segment.start) is not date or type(segment.end_exclusive) is not date:
            raise ValueError("请填写有效的生效日期")
        if segment.start >= segment.end_exclusive:
            raise ValueError("结束日期须晚于开始日期")
        _number(segment.annual_salary, "年薪")
        if previous_end is not None and segment.start < previous_end:
            raise ValueError("薪资生效时段重叠，请先核对")
        previous_end = segment.end_exclusive
    with localcontext() as context:
        context.prec = 40
        amount = Decimal("0")
        for month in range(1, 13):
            start = date(year, month, 1)
            end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            days = Decimal(calendar.monthrange(year, month)[1])
            for segment in ordered:
                left, right = max(start, segment.start), min(end, segment.end_exclusive)
                if left < right:
                    amount += segment.annual_salary / TWELVE * Decimal((right - left).days) / days
        return _money(amount)


def daily_monthly_basis(annual_salary: Decimal, monthly_ratio: Decimal) -> Decimal:
    """日常月基数，集中款不叠加；全额基数调用时比例传1。"""
    _number(annual_salary, "年薪")
    _number(monthly_ratio, "月发比例")
    if monthly_ratio > ONE:
        raise ValueError("月发比例不能超过100%")
    with localcontext() as context:
        context.prec = 40
        return _money(annual_salary / TWELVE * monthly_ratio)


def allocate_annual_amount(amount: Decimal, month_ratios: list[tuple[int, Decimal]]) -> dict[int, Decimal]:
    """把明确的集中发放总额分配到月份，最后一月承接分差。

    总额须已核对到分；不在此推定全年在职或扣除已发，也不登记发放。
    """
    _number(amount, "待分配金额")
    if amount != _money(amount):
        raise ValueError("待分配金额须先核对到分")
    if not 1 <= len(month_ratios) <= 12:
        raise ValueError("请选择1至12个发放月份")
    ratios = {}
    for month, ratio in month_ratios:
        if type(month) is not int or not 1 <= month <= 12 or month in ratios:
            raise ValueError("发放月份须为1至12月且不能重复")
        _number(ratio, "分配比例")
        if ratio <= 0 or ratio > ONE:
            raise ValueError("各月分配比例须大于0且不超过100%")
        ratios[month] = ratio
    with localcontext() as context:
        context.prec = 40
        if sum(ratios.values(), Decimal("0")) != ONE:
            raise ValueError("各月分配比例合计须为100%")
        # 先向下保留到分，最后一月补差，避免小额多月四舍五入后变负数。
        from decimal import ROUND_DOWN
        months = sorted(ratios)
        result = {month: (amount * ratios[month]).quantize(CENT, rounding=ROUND_DOWN) for month in months[:-1]}
        result[months[-1]] = amount - sum(result.values(), Decimal("0"))
        return result
