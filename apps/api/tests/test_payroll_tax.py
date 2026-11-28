"""个税计算测试（累计预扣法）。

**数值均为手工核算复核**，不是从代码反推的——
否则测试只会固化实现的错误。
"""
from decimal import Decimal

import pytest

from app.services.payroll_tax import (
    MONTHLY_THRESHOLD,
    TAX_BRACKETS,
    SPECIAL_DEDUCTION_MONTHLY,
    TaxInput,
    TaxLedgerState,
    TaxRuleError,
    compute_tax,
    cumulative_tax,
    find_bracket,
    sum_special_additional,
)

D = Decimal


def ledger(year=2026):
    return TaxLedgerState(tax_year=year)


class TestTaxBrackets:
    def test_zero_in_first_bracket(self):
        assert find_bracket(D("0")).rate == D("0.03")

    def test_36000_boundary(self):
        # 36000 属于第二档（下界闭）
        assert find_bracket(D("36000")).rate == D("0.10")

    def test_just_below_boundary(self):
        assert find_bracket(D("35999.99")).rate == D("0.03")

    def test_144000_boundary(self):
        assert find_bracket(D("144000")).rate == D("0.20")

    def test_top_bracket_no_upper(self):
        assert find_bracket(D("10000000")).rate == D("0.45")

    def test_negative_rejected(self):
        """负数不是"免税"，是数据错误——必须报错不能当 0。"""
        with pytest.raises(TaxRuleError):
            find_bracket(D("-1"))

    def test_brackets_no_overlap(self):
        """税率区间不得重叠：重叠会导致"命中不到唯一区间"。"""
        for i, a in enumerate(TAX_BRACKETS):
            for b in TAX_BRACKETS[i + 1:]:
                if a.upper is None:
                    continue
                assert a.upper <= b.lower, f"{a} 与 {b} 重叠"

    def test_brackets_contiguous(self):
        """区间必须连续，不能有空洞导致匹配不到。"""
        for i in range(len(TAX_BRACKETS) - 1):
            assert TAX_BRACKETS[i].upper == TAX_BRACKETS[i + 1].lower

    def test_brackets_cover_zero_to_infinity(self):
        assert TAX_BRACKETS[0].lower == 0
        assert TAX_BRACKETS[-1].upper is None


class TestCumulativeTax:
    """速算扣除数用法校验（手工核算）。"""

    def test_zero_tax(self):
        assert cumulative_tax(D("0")) == D("0")

    def test_below_threshold(self):
        # 36000 × 3% − 0 = 1080
        assert cumulative_tax(D("36000")) == D("1080.00")

    def test_second_bracket(self):
        # 100000 × 10% − 2520 = 7480
        assert cumulative_tax(D("100000")) == D("7480.00")

    def test_third_bracket(self):
        # 200000 × 20% − 16920 = 23080
        assert cumulative_tax(D("200000")) == D("23080.00")

    def test_top_bracket(self):
        # 1000000 × 45% − 181920 = 268080
        assert cumulative_tax(D("1000000")) == D("268080.00")

    def test_continuous_across_boundary(self):
        """跨档时税额应连续（不出现跳变）。"""
        before = cumulative_tax(D("35999.99"))
        after = cumulative_tax(D("36000"))
        # 36000 处跳到 10% 档：36000×10%−2520 = 1080，与上一档末值一致
        assert abs(after - before) < D("2"), f"跨档跳变过大：{before} → {after}"

    def test_monotonic(self):
        """税额必须单调不减。"""
        vals = [cumulative_tax(D(x)) for x in (0, 20000, 35999, 36000, 100000, 500000, 999999, 1000000)]
        for i in range(len(vals) - 1):
            assert vals[i] <= vals[i + 1], f"非单调：{vals}"


class TestSpecialAdditional:
    def test_sum_children_education(self):
        assert sum_special_additional({"children_education": D("1000")}) == D("1000.00")

    def test_sum_multiple(self):
        r = sum_special_additional({
            "children_education": D("1000"),
            "housing_rent": D("1500"),
            "elderly_support": D("3000"),
        })
        assert r == D("5500.00")

    def test_empty(self):
        assert sum_special_additional({}) == D("0.00")

    def test_unknown_item_rejected(self):
        """未知项目必须报错而非忽略。

        忽略会导致配置拼写错误静默生效，员工被多扣税。
        """
        with pytest.raises(TaxRuleError):
            sum_special_additional({"typo_key": D("1000")})

    def test_error_lists_valid_items(self):
        try:
            sum_special_additional({"nope": D("1")})
        except TaxRuleError as e:
            assert "children_education" in str(e)


class TestComputeTaxSingleMonth:
    """单月（1 月，无累计）核算，手工复核。"""

    def test_salary_below_threshold_no_tax(self):
        """月薪 8000，减除 5000 + 社保 1000 = 2000 应税 → 60 元税。"""
        r = compute_tax(
            TaxInput(income=D("8000"), special_deduction=D("1000"), month_index=1),
            ledger(),
        )
        assert r.cumulative_taxable == D("2000")
        assert r.month_tax == D("60.00")

    def test_no_deduction_low_income(self):
        """8000 − 5000 = 3000 → 90 元。"""
        r = compute_tax(TaxInput(income=D("8000"), month_index=1), ledger())
        assert r.month_tax == D("90.00")

    def test_income_below_threshold(self):
        """收入 4000 低于起征点 → 0。"""
        r = compute_tax(TaxInput(income=D("4000"), month_index=1), ledger())
        assert r.month_tax == D("0.00")

    def test_special_additional_reduces_tax(self):
        base = compute_tax(TaxInput(income=D("20000"), month_index=1), ledger())
        with_ded = compute_tax(
            TaxInput(
                income=D("20000"),
                special_additional={"children_education": D("1000")},
                month_index=1,
            ),
            ledger(),
        )
        assert with_ded.month_tax < base.month_tax

    def test_ledger_not_mutated(self):
        """试算不得修改台账——只在锁定时累加（P3/P4）。"""
        led = ledger()
        compute_tax(TaxInput(income=D("10000"), month_index=1), led)
        assert led.cumulative_income == D("0"), "试算污染了传入的台账"
        assert led.cumulative_tax_paid == D("0")

    def test_result_carries_rate(self):
        """5 万月薪 − 5000 起征点 = 45000，落在第二档 10%（不是 3%）。

        服务器实测纠正：原断言写 0.03 是我算错了档位。
        """
        r = compute_tax(TaxInput(income=D("50000"), month_index=1), ledger())
        assert r.cumulative_taxable == D("45000")
        assert r.tax_rate == D("0.10")

    def test_low_income_carries_low_rate(self):
        """收入较低时才落在 3% 档。"""
        r = compute_tax(TaxInput(income=D("20000"), month_index=1), ledger())
        assert r.cumulative_taxable == D("15000")
        assert r.tax_rate == D("0.03")


class TestCumulativeMethod:
    """多月累计：核心是"本月税 = 累计应纳 − 累计已缴"。"""

    def test_two_months_accumulate(self):
        led = ledger()
        # 1 月：10000 − 5000 = 5000 → 150
        r1 = compute_tax(TaxInput(income=D("10000"), month_index=1), led)
        assert r1.month_tax == D("150.00")
        led = r1.ledger_after

        # 2 月累计：20000 − 10000 = 10000 → 300；本月 300−150 = 150
        r2 = compute_tax(TaxInput(income=D("10000"), month_index=2), led)
        assert r2.cumulative_taxable == D("10000")
        assert r2.month_tax == D("150.00")
        assert r2.ledger_after.cumulative_tax_paid == D("300.00")

    def test_tax_rate_crosses_bracket_in_year(self):
        """年中累计收入突破 36000 时税率档会跳档。"""
        led = ledger()
        # 前 3 月各 20000：累计 60000
        last = None
        for m in (1, 2, 3):
            last = compute_tax(TaxInput(income=D("20000"), month_index=m), led)
            led = last.ledger_after
        assert led.cumulative_income == D("60000")
        # 累计应纳税所得额 = 60000 − 15000 = 45000 → 第二档
        assert find_bracket(D("45000")).rate == D("0.10")
        assert last is not None
        assert last.cumulative_tax_due == cumulative_tax(D("45000"))

    def test_threshold_scales_with_months(self):
        """减除费用随月份增长：5 月累计减除 5000×5 = 25000。

        服务器实测纠正：原注释写成 15000、断言 135000，都算错了。
        """
        led = ledger()
        last = None
        for m in range(1, 6):
            last = compute_tax(TaxInput(income=D("30000"), month_index=m), led)
            led = last.ledger_after
        # 累计收入 150000 − 25000(5000×5) = 125000，无其他扣除
        assert led.cumulative_income == D("150000")
        assert last is not None and last.cumulative_taxable == D("125000")

    def test_cumulative_paid_tracks_month_tax(self):
        led = ledger()
        total = D("0")
        for m in range(1, 7):
            r = compute_tax(TaxInput(income=D("18000"), month_index=m), led)
            led = r.ledger_after
            total += r.month_tax
        assert led.cumulative_tax_paid == total

    def test_high_income_full_year(self):
        """年薪 60 万的粗算：应纳税所得额 600000−60000 = 540000。"""
        led = ledger()
        monthly = D("50000")
        last = None
        for m in range(1, 13):
            last = compute_tax(TaxInput(income=monthly, month_index=m), led)
            led = last.ledger_after
        assert led.cumulative_income == D("600000")
        assert last is not None and last.cumulative_taxable == D("540000")
        assert led.cumulative_tax_paid == cumulative_tax(D("540000"))


class TestNegativeTaxClampedToZero:
    def test_income_drops_month_tax_zero_not_negative(self):
        """收入下降导致累计已缴超应缴时，本月预扣 0，不返回负数。

        返回负数会被当成"退税"直接扣减员工工资，是严重错误。
        """
        led = ledger()
        # 1 月高收入
        r1 = compute_tax(TaxInput(income=D("100000"), month_index=1), led)
        led = r1.ledger_after
        assert r1.month_tax > 0

        # 2 月无收入
        r2 = compute_tax(TaxInput(income=D("0"), month_index=2), led)
        assert r2.month_tax == D("0.00"), "本月税不应为负"

    def test_cumulative_paid_not_reduced(self):
        """本月税为 0 时，累计已缴不能倒扣。"""
        led = ledger()
        r1 = compute_tax(TaxInput(income=D("100000"), month_index=1), led)
        led = r1.ledger_after
        before = led.cumulative_tax_paid
        r2 = compute_tax(TaxInput(income=D("0"), month_index=2), led)
        assert r2.ledger_after.cumulative_tax_paid >= before


class TestInvalidInputs:
    def test_month_index_zero_rejected(self):
        with pytest.raises(TaxRuleError):
            compute_tax(TaxInput(income=D("1000"), month_index=0), ledger())

    def test_month_index_13_rejected(self):
        with pytest.raises(TaxRuleError):
            compute_tax(TaxInput(income=D("1000"), month_index=13), ledger())

    def test_valid_month_range(self):
        for m in range(1, 13):
            r = compute_tax(TaxInput(income=D("1000"), month_index=m), ledger())
            assert r.month_tax >= 0


class TestThresholdConstant:
    def test_monthly_threshold_is_5000(self):
        """用户确认口径：个税起征点每月 5000。"""
        assert MONTHLY_THRESHOLD == D("5000")

    def test_special_deduction_standards(self):
        assert SPECIAL_DEDUCTION_MONTHLY["children_education"] == D("2000")
        assert SPECIAL_DEDUCTION_MONTHLY["infant_care"] == D("2000")
        assert SPECIAL_DEDUCTION_MONTHLY["elderly_support"] == D("3000")


class TestPrecision:
    def test_no_float_contamination(self):
        """金额全程 Decimal，不出现 float 精度问题。"""
        r = compute_tax(TaxInput(income=D("12345.67"), month_index=1), ledger())
        assert isinstance(r.month_tax, Decimal)

    def test_rounds_to_cents(self):
        r = compute_tax(TaxInput(income=D("10000.005"), month_index=1), ledger())
        assert r.month_tax.as_tuple().exponent == -2

    def test_two_decimal_precision(self):
        r = compute_tax(TaxInput(income=D("8888.88"), month_index=1), ledger())
        assert r.month_tax == r.month_tax.quantize(D("0.01"))
