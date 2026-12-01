"""个税计算（累计预扣法）。

对应 docs/design/payroll-engine.md §7.2。

用户确认口径：个税按最新标准，专项附加扣除读薪资档案。

核心原则（P6 失败安全）：税率区间**必须唯一命中**，
命中不到一律报错阻断——绝不能猜一个税率，那等于给员工少扣税（违法）。

所有金额用 Decimal，禁用 float（INV-005）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

# 起征点：每月 5000 元（月度减除费用）
MONTHLY_THRESHOLD = Decimal("5000")


class TaxRuleError(Exception):
    """个税规则缺失或不合法。

    fail-safe：宁可阻断算薪，也不猜税率。
    """


def q2(v: Decimal) -> Decimal:
    """量化到分（四舍五入）。"""
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class TaxBracket:
    """税率区间。

    lower 闭、upper 开（最后一档 upper 为 None 表示无上限）。
    速算扣除数用于"累计应纳税额 = 累计应纳税所得额 × 税率 − 速算扣除数"。
    """

    lower: Decimal
    upper: Decimal | None
    rate: Decimal
    quick_deduction: Decimal


# 综合所得个人所得税税率表（年度累计应纳税所得额）
TAX_BRACKETS: tuple[TaxBracket, ...] = (
    TaxBracket(Decimal("0"), Decimal("36000"), Decimal("0.03"), Decimal("0")),
    TaxBracket(Decimal("36000"), Decimal("144000"), Decimal("0.10"), Decimal("2520")),
    TaxBracket(Decimal("144000"), Decimal("300000"), Decimal("0.20"), Decimal("16920")),
    TaxBracket(Decimal("300000"), Decimal("420000"), Decimal("0.25"), Decimal("31920")),
    TaxBracket(Decimal("420000"), Decimal("660000"), Decimal("0.30"), Decimal("52920")),
    TaxBracket(Decimal("660000"), Decimal("960000"), Decimal("0.35"), Decimal("85920")),
    TaxBracket(Decimal("960000"), None, Decimal("0.45"), Decimal("181920")),
)

# 专项附加扣除标准（月度）
SPECIAL_DEDUCTION_MONTHLY = {
    "children_education": Decimal("2000"),      # 2023年起每孩月度标准；实际分摊由HR核对，不自动套给员工
    "continuing_education": Decimal("400"),     # 继续教育
    "serious_illness": Decimal("0"),            # 大病医疗（年度汇算，此处不按月扣）
    "housing_loan_interest": Decimal("1000"),   # 住房贷款利息
    "housing_rent": Decimal("1500"),            # 住房租金
    "elderly_support": Decimal("3000"),         # 赡养老人
    "infant_care": Decimal("2000"),             # 2023年起每孩月度标准；实际扣除仍须明确填报
}


def find_bracket(taxable: Decimal, brackets: tuple[TaxBracket, ...] = TAX_BRACKETS) -> TaxBracket:
    """按累计应纳税所得额定位税率区间。

    必须唯一命中；否则报错（fail-safe）。
    """
    if taxable < 0:
        raise TaxRuleError(f"累计应纳税所得额不能为负：{taxable}")

    hits = [
        b for b in brackets
        if taxable >= b.lower and (b.upper is None or taxable < b.upper)
    ]
    if len(hits) == 0:
        raise TaxRuleError(f"税率表中无区间匹配 {taxable}，请检查税率表配置")
    if len(hits) > 1:
        raise TaxRuleError(
            f"税率表区间重叠，{taxable} 同时命中 "
            f"{[str(b.lower) for b in hits]}，请修正配置"
        )
    return hits[0]


def cumulative_tax(taxable: Decimal, brackets: tuple[TaxBracket, ...] = TAX_BRACKETS) -> Decimal:
    """累计应纳税额 = 累计应纳税所得额 × 税率 − 速算扣除数。"""
    if taxable <= 0:
        return Decimal("0")
    bracket = find_bracket(taxable, brackets)
    return q2(taxable * bracket.rate - bracket.quick_deduction)


@dataclass
class TaxInput:
    """本月个税计算输入。"""

    # 本月各项收入
    income: Decimal = Decimal("0")
    # 本月免税收入（如一次性补贴免税部分）
    tax_free_income: Decimal = Decimal("0")
    # 本月专项扣除：社保 + 公积金个人部分
    special_deduction: Decimal = Decimal("0")
    # 专项附加扣除（按项目字典；零值项可省略）
    special_additional: dict[str, Decimal] = field(default_factory=dict)
    # 其他依法扣除（如年金、商业健康险）
    other_deduction: Decimal = Decimal("0")
    # 当月序号 1..12
    month_index: int = 1


@dataclass
class TaxLedgerState:
    """年度累计台账（每人一行）。"""

    tax_year: int
    cumulative_income: Decimal = Decimal("0")
    cumulative_tax_free: Decimal = Decimal("0")
    cumulative_special_deduction: Decimal = Decimal("0")
    cumulative_special_additional: Decimal = Decimal("0")
    cumulative_other_deduction: Decimal = Decimal("0")
    cumulative_tax_paid: Decimal = Decimal("0")

    def copy(self) -> "TaxLedgerState":
        return TaxLedgerState(
            tax_year=self.tax_year,
            cumulative_income=self.cumulative_income,
            cumulative_tax_free=self.cumulative_tax_free,
            cumulative_special_deduction=self.cumulative_special_deduction,
            cumulative_special_additional=self.cumulative_special_additional,
            cumulative_other_deduction=self.cumulative_other_deduction,
            cumulative_tax_paid=self.cumulative_tax_paid,
        )


def sum_special_additional(items: dict[str, Decimal]) -> Decimal:
    """汇总专项附加扣除。

    未知项目名**报错**而非忽略：漏算会让员工多缴税，
    而"忽略不认识的项目"会让配置错误静默生效。
    """
    total = Decimal("0")
    for key, value in items.items():
        if key not in SPECIAL_DEDUCTION_MONTHLY:
            raise TaxRuleError(
                f"未知的专项附加扣除项目「{key}」，"
                f"合法项：{sorted(SPECIAL_DEDUCTION_MONTHLY)}"
            )
        total += Decimal(str(value))
    return q2(total)


@dataclass
class TaxResult:
    """个税计算结果（可解释）。"""

    month_tax: Decimal            # 本月应预扣
    cumulative_taxable: Decimal   # 累计应纳税所得额
    cumulative_tax_due: Decimal   # 累计应纳税额
    cumulative_tax_paid_before: Decimal
    tax_rate: Decimal
    quick_deduction: Decimal
    ledger_after: TaxLedgerState

    def to_dict(self) -> dict:
        return {
            "month_tax": str(self.month_tax),
            "cumulative_taxable": str(self.cumulative_taxable),
            "cumulative_tax_due": str(self.cumulative_tax_due),
            "cumulative_tax_paid_before": str(self.cumulative_tax_paid_before),
            "tax_rate": str(self.tax_rate),
            "quick_deduction": str(self.quick_deduction),
        }


def compute_tax(inp: TaxInput, ledger: TaxLedgerState, *,
                monthly_threshold: Decimal = MONTHLY_THRESHOLD,
                brackets: tuple[TaxBracket, ...] = TAX_BRACKETS,
                allow_zero_employment_months: bool = False) -> TaxResult:
    """累计预扣法计算本月个税。

    只返回结果，**不修改**传入的 ledger——由调用方在锁定时才落库（P3/P4）。
    """
    if not (0 if allow_zero_employment_months else 1) <= inp.month_index <= 12:
        raise TaxRuleError(f"月份序号必须在 1-12 之间，收到 {inp.month_index}")

    new = ledger.copy()

    special_additional = sum_special_additional(inp.special_additional)

    new.cumulative_income += Decimal(str(inp.income))
    new.cumulative_tax_free += Decimal(str(inp.tax_free_income))
    new.cumulative_special_deduction += Decimal(str(inp.special_deduction))
    new.cumulative_special_additional += special_additional
    new.cumulative_other_deduction += Decimal(str(inp.other_deduction))

    # 累计减除费用 = 5000 × 已发薪月份数（含本月）
    threshold = monthly_threshold * Decimal(inp.month_index)

    taxable = (
        new.cumulative_income
        - new.cumulative_tax_free
        - threshold
        - new.cumulative_special_deduction
        - new.cumulative_special_additional
        - new.cumulative_other_deduction
    )
    if taxable < 0:
        taxable = Decimal("0")

    due = cumulative_tax(taxable, brackets)
    bracket = find_bracket(taxable, brackets) if taxable > 0 else brackets[0]

    month_tax = q2(due - new.cumulative_tax_paid)
    if month_tax < 0:
        # 累计已缴超过应缴（换工作等导致收入下降），
        # 本月预扣 0，差额留待汇算清缴。**不能返回负数当退稅。**
        month_tax = Decimal("0")

    new.cumulative_tax_paid = q2(new.cumulative_tax_paid + month_tax)

    return TaxResult(
        month_tax=month_tax,
        cumulative_taxable=taxable,
        cumulative_tax_due=due,
        cumulative_tax_paid_before=ledger.cumulative_tax_paid,
        tax_rate=bracket.rate,
        quick_deduction=bracket.quick_deduction,
        ledger_after=new,
    )
