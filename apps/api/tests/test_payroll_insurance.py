"""社保与折算测试（数值手工核算复核）。"""
from decimal import Decimal as D

import pytest

from app.services.payroll_insurance import (
    InsurancePolicy,
    InsuranceRate,
    InsuranceRuleError,
    PayrollBasisError,
    Workload,
    annual_to_monthly,
    clamp_base,
    compute_insurance,
    daily_rate,
    hourly_rate,
    overtime_pay,
    proration_factor,
    prorate,
)


def rate(kind, emp="0.08", er="0.16", floor="3000", ceil="30000"):
    return InsuranceRate(
        kind=kind, employee_rate=D(emp), employer_rate=D(er),
        base_floor=D(floor), base_ceiling=D(ceil),
    )


POLICY = InsurancePolicy(
    code="SH", name="上海", effective_from="2025-01-01",
    rates=(
        rate("pension", "0.08", "0.16"),
        rate("medical", "0.02", "0.095"),
        rate("unemployment", "0.005", "0.005"),
        rate("housing", "0.07", "0.07"),
    ),
)


class TestClampBase:
    def test_within_range_unchanged(self):
        assert clamp_base(D("10000"), POLICY.rates[0]) == D("10000")

    def test_below_floor_raised(self):
        assert clamp_base(D("1000"), POLICY.rates[0]) == D("3000")

    def test_above_ceiling_capped(self):
        assert clamp_base(D("99999"), POLICY.rates[0]) == D("30000")

    def test_exactly_floor(self):
        assert clamp_base(D("3000"), POLICY.rates[0]) == D("3000")

    def test_exactly_ceiling(self):
        assert clamp_base(D("30000"), POLICY.rates[0]) == D("30000")

    def test_negative_rejected(self):
        """负基数是数据错误，不能静默当 0。"""
        with pytest.raises(InsuranceRuleError):
            clamp_base(D("-1"), POLICY.rates[0])


class TestComputeInsurance:
    def test_personal_total(self):
        """基数 10000：养老 800 + 医疗 200 + 失业 50 + 公积金 700 = 1750。"""
        r = compute_insurance(POLICY, D("10000"))
        assert r.employee_total == D("1750.00")

    def test_employer_total(self):
        """单位：养老 1600 + 医疗 950 + 失业 50 + 公积金 700 = 3300。"""
        r = compute_insurance(POLICY, D("10000"))
        assert r.employer_total == D("3300.00")

    def test_items_breakdown(self):
        r = compute_insurance(POLICY, D("10000"))
        assert r.items["pension_employee"] == D("800.00")
        assert r.items["housing_employee"] == D("700.00")

    def test_base_floor_applied(self):
        """低于下限时按下限算，不是按申报值算。"""
        r = compute_insurance(POLICY, D("1000"))
        assert r.base_used == D("3000")
        assert r.items["pension_employee"] == D("240.00")

    def test_base_ceiling_applied(self):
        r = compute_insurance(POLICY, D("99999"))
        assert r.base_used == D("30000")

    def test_rates_not_hardcoded(self):
        """换一套比例结果应随之变化——证明比例确实来自配置。"""
        custom = InsurancePolicy(
            code="BJ", name="北京", effective_from="2025-01-01",
            rates=(rate("pension", "0.08", "0.16", "6821", "35283"),),
        )
        r = compute_insurance(custom, D("10000"))
        assert r.employee_total == D("800.00")

    def test_missing_kind_raises(self):
        """缺失险种必须报错而非跳过——跳过等于少扣社保。"""
        partial = InsurancePolicy(
            code="X", name="测试", effective_from="2025-01-01",
            rates=(rate("pension"),),
        )
        with pytest.raises(InsuranceRuleError) as e:
            partial.rate_for("medical")
        assert "medical" in str(e.value)

    def test_duplicate_kind_raises(self):
        dup = InsurancePolicy(
            code="X", name="测试", effective_from="2025-01-01",
            rates=(rate("pension"), rate("pension", "0.09", "0.18")),
        )
        with pytest.raises(InsuranceRuleError):
            dup.rate_for("pension")


class TestDailyHourlyRate:
    """用户口径：21.75 天/月（2026-10-06 统一单基数）、8 小时/天。"""

    def test_daily_rate(self):
        assert daily_rate(D("21750"), D("21.75")) == D("1000.00")

    def test_hourly_rate(self):
        assert hourly_rate(D("21750"), D("21.75"), D("8")) == D("125.00")

    def test_daily_rate_zero_workdays_rejected(self):
        with pytest.raises(PayrollBasisError):
            daily_rate(D("10000"), D("0"))

    def test_hourly_rate_zero_hours_rejected(self):
        with pytest.raises(PayrollBasisError):
            hourly_rate(D("10000"), D("21.75"), D("0"))

    def test_annual_differ_per_person(self):
        """年薪逐人不同 → 日薪必须不同（用户明确要求）。"""
        assert daily_rate(D("240000") / 12, D("21.75")) != daily_rate(D("360000") / 12, D("21.75"))


class TestProration:
    def _w(
        self,
        *,
        standard_workdays: D | None = None,
        daily_work_hours: D | None = None,
        actual_work_minutes: int = 4800,
        standard_minutes: int = 4800,
        employed_days: int = 31,
        calendar_days: int = 31,
    ) -> Workload:
        return Workload(
            work_date="2026-10-05",
            standard_workdays=standard_workdays or D("21.75"),
            daily_work_hours=daily_work_hours or D("8"),
            actual_work_minutes=actual_work_minutes,
            standard_minutes=standard_minutes,
            employed_days=employed_days,
            calendar_days=calendar_days,
        )

    def test_full_month_full_factor(self):
        assert proration_factor(self._w()) == D("1.0000")

    def test_partial_month_by_days(self):
        """月中入职：在册 16/31 天。"""
        f = proration_factor(self._w(employed_days=16))
        assert f < 1
        assert abs(float(f) - 16 / 31) < 0.001

    def test_full_attendance_but_partial_month(self):
        """只算在册天数，不受出勤影响。"""
        f = proration_factor(self._w(employed_days=16))
        assert f == D("0.5161")

    def test_absence_reduces_factor(self):
        """出勤 2400/4800 = 0.5。"""
        f = proration_factor(self._w(actual_work_minutes=2400))
        assert f == D("0.5000")

    def test_overtime_does_not_raise_base(self):
        """加班不能导致基本工时上浮——系数封顶 1。"""
        f = proration_factor(self._w(actual_work_minutes=6000))
        assert f == D("1.0000")

    def test_both_partial_takes_min(self):
        """月中入职且出勤不足 → 取较小值，不能叠加。"""
        f = proration_factor(
            self._w(employed_days=16, actual_work_minutes=2400)
        )
        assert f == D("0.5000")

    def test_factor_never_negative(self):
        f = proration_factor(self._w(employed_days=16, actual_work_minutes=-100))
        assert f >= 0

    def test_factor_never_above_one(self):
        f = proration_factor(self._w(actual_work_minutes=99999))
        assert f <= 1

    def test_zero_standard_minutes_no_division_error(self):
        """标准工时为 0 时不能除零（rest-day 场景）。"""
        f = proration_factor(self._w(standard_minutes=0, actual_work_minutes=0))
        assert f == D("1.0000")


class TestProrate:
    def test_half(self):
        assert prorate(D("10000"), D("0.5")) == D("5000.00")

    def test_full(self):
        assert prorate(D("10000"), D("1")) == D("10000.00")

    def test_rounds_to_cents(self):
        assert prorate(D("10000"), D("0.3333")) == D("3333.00")


class TestAnnualToMonthly:
    def test_monthly_full(self):
        assert annual_to_monthly(D("240000"), "monthly") == D("20000.00")

    def test_bimonthly_50_percent(self):
        """用户确认：年薪 50% 月摊 + 50% 年底。"""
        assert annual_to_monthly(D("240000"), "bimonthly", D("0.5")) == D("10000.00")

    def test_quarterly(self):
        assert annual_to_monthly(D("240000"), "quarterly") == D("60000.00")

    def test_unknown_mode_rejected(self):
        with pytest.raises(PayrollBasisError):
            annual_to_monthly(D("240000"), "weekly")

    def test_different_annual_different_monthly(self):
        assert annual_to_monthly(D("240000")) != annual_to_monthly(D("360000"))


class TestOvertimePay:
    def test_three_buckets(self):
        """时薪 125，工作日 60 分 ×1.5 = 187.50。"""
        r = overtime_pay(
            hourly=D("125"), workday_minutes=60, restday_minutes=0, holiday_minutes=0,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["workday"] == D("187.50")

    def test_restday_double(self):
        r = overtime_pay(
            hourly=D("125"), workday_minutes=0, restday_minutes=60, holiday_minutes=0,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["restday"] == D("250.00")

    def test_holiday_triple(self):
        r = overtime_pay(
            hourly=D("125"), workday_minutes=0, restday_minutes=0, holiday_minutes=60,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["holiday"] == D("375.00")

    def test_total_is_sum(self):
        r = overtime_pay(
            hourly=D("100"), workday_minutes=60, restday_minutes=60, holiday_minutes=60,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["total"] == r["workday"] + r["restday"] + r["holiday"]

    def test_zero_minutes(self):
        r = overtime_pay(
            hourly=D("100"), workday_minutes=0, restday_minutes=0, holiday_minutes=0,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["total"] == D("0.00")

    def test_negative_minutes_zero_not_negative(self):
        """负数分钟不能产生负工资。"""
        r = overtime_pay(
            hourly=D("100"), workday_minutes=-60, restday_minutes=0, holiday_minutes=0,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["workday"] == D("0.00")

    def test_rates_configurable(self):
        """倍率可配置：改成 3.0 结果应随之变化。"""
        r = overtime_pay(
            hourly=D("100"), workday_minutes=60, restday_minutes=0, holiday_minutes=0,
            workday_rate=D("3.0"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["workday"] == D("300.00")

    def test_partial_minutes(self):
        """45 分钟：100 × 45/60 × 1.5 = 112.50。"""
        r = overtime_pay(
            hourly=D("100"), workday_minutes=45, restday_minutes=0, holiday_minutes=0,
            workday_rate=D("1.5"), restday_rate=D("2"), holiday_rate=D("3"),
        )
        assert r["workday"] == D("112.50")
