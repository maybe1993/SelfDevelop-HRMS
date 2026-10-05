"""薪资折算基准（纯函数，无外部依赖，可本地静态检查与单元测试）。

用户 2026-10-05 确认的口径：
- 考勤/日薪折算：**21.71 天/月**（可配置，见 settings.STANDARD_WORKDAYS）
- 加班费基数：月计薪天数 21.75（法定，与 21.71 区分，不可混用）
- 日标准工时：8 小时
- 加班倍率：工作日 1.5 / 休息日 2 / 法定节假日 3

设计约束（INV-029）：这些值来自配置，**不得硬编码进公式**。
本模块提供纯函数实现，金额一律用 Decimal，禁止 float。
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

# --- 折算基准 ---
STANDARD_WORKDAYS = Decimal("21.71")      # 月工作日：日薪折算用
MONTHLY_SALARY_DAYS = Decimal("21.75")    # 月计薪天数：加班费基数（法定）
DAILY_WORK_HOURS = Decimal("8")           # 日标准工时

# --- 加班倍率（用户确认）---
WORKDAY_OT_MULTIPLIER = Decimal("1.5")
RESTDAY_OT_MULTIPLIER = Decimal("2")
HOLIDAY_OT_MULTIPLIER = Decimal("3")

OVERTIME_MULTIPLIERS: dict[str, Decimal] = {
    "workday": WORKDAY_OT_MULTIPLIER,
    "restday": RESTDAY_OT_MULTIPLIER,
    "holiday": HOLIDAY_OT_MULTIPLIER,
}

TWO_PLACES = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    """金额量化到 2 位，四舍五入（HALF_UP），与财务口径一致。"""
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def daily_rate(base_salary: Decimal) -> Decimal:
    """日薪 = 月薪 / 折算月工作日(21.71)。

    注意：此处**不使用** 21.75，那是加班费基数，两者口径不同。
    """
    return _money(Decimal(base_salary) / STANDARD_WORKDAYS)


def hourly_rate(base_salary: Decimal) -> Decimal:
    """时薪 = 月薪 / 21.71 / 8。"""
    return _money(Decimal(base_salary) / STANDARD_WORKDAYS / DAILY_WORK_HOURS)


def daily_rate_for_annual(annual_salary: Decimal, proration_ratio: Decimal) -> Decimal:
    """年薪折算日薪 = 年薪 × 月发放比例 / 12 / 21.71。

    年薪金额逐人不同（存于员工薪资档案），由调用方传入。
    """
    return _money(
        Decimal(annual_salary) * Decimal(proration_ratio) / Decimal("12") / STANDARD_WORKDAYS
    )


def absent_deduction(base_salary: Decimal, absent_days: Decimal) -> Decimal:
    """缺勤扣款 = 日薪 × 缺勤天数。"""
    return _money(daily_rate(base_salary) * Decimal(absent_days))


def overtime_pay(
    hours: Decimal, multiplier: Decimal, rate: Decimal
) -> Decimal:
    """加班费 = 工时 × 时薪 × 倍率。

    倍率由调用方从生效日期化的倍率表解析后传入，本函数不内置任何倍率。

    Raises:
        ValueError: 倍率不是有效数字（如传入了类型名而非倍率值），
            或为负数。避免 decimal.InvalidOperation 这种难以定位的底层异常。
    """
    try:
        m = Decimal(multiplier)
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ValueError(f"加班倍率必须是有效数字，收到：{multiplier!r}") from exc
    if m < 0:
        raise ValueError(f"加班倍率不能为负，收到：{multiplier!r}")
    return _money(Decimal(hours) * Decimal(rate) * m)


def piecework_amount(quantity: Decimal, unit_price: Decimal) -> Decimal:
    """计件金额 = 数量 × 单价（单价按该月生效版本解析后传入）。"""
    return _money(Decimal(quantity) * Decimal(unit_price))