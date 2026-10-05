"""薪资折算基准测试。

对应用户 2026-10-05 确认的口径：
- 考勤/日薪折算月工作日 = 21.71（可配置）
- 加班费基数 = 月计薪天数 21.75（法定，与上面区分）
- 日标准工时 = 8
- 加班倍率：工作日 1.5 / 休息日 2 / 法定节假日 3
"""
from decimal import Decimal

import pytest

from app.services.payroll_basis import (
    DAILY_WORK_HOURS,
    HOLIDAY_OT_MULTIPLIER,
    MONTHLY_SALARY_DAYS,
    OVERTIME_MULTIPLIERS,
    RESTDAY_OT_MULTIPLIER,
    STANDARD_WORKDAYS,
    WORKDAY_OT_MULTIPLIER,
    daily_rate,
    hourly_rate,
    overtime_pay,
)


class TestBasisConstants:
    def test_standard_workdays_is_21_71(self):
        """用户确认：考勤按 21.71 天/月。"""
        assert STANDARD_WORKDAYS == Decimal("21.71")

    def test_monthly_salary_days_is_21_75(self):
        """加班费基数为法定月计薪天数 21.75，与日薪折算的 21.71 区分。"""
        assert MONTHLY_SALARY_DAYS == Decimal("21.75")

    def test_daily_work_hours_is_8(self):
        assert DAILY_WORK_HOURS == Decimal("8")

    def test_overtime_multipliers(self):
        """用户确认 1.5 / 2 / 3 倍。"""
        assert WORKDAY_OT_MULTIPLIER == Decimal("1.5")
        assert RESTDAY_OT_MULTIPLIER == Decimal("2")
        assert HOLIDAY_OT_MULTIPLIER == Decimal("3")

    def test_multiplier_mapping(self):
        assert OVERTIME_MULTIPLIERS["workday"] == Decimal("1.5")
        assert OVERTIME_MULTIPLIERS["restday"] == Decimal("2")
        assert OVERTIME_MULTIPLIERS["holiday"] == Decimal("3")


class TestDailyRate:
    def test_daily_rate_uses_21_71(self):
        base = Decimal("21710")  # 月薪 21710 元 → 日薪 1000
        assert daily_rate(base) == Decimal("1000.00")

    def test_daily_rate_precision_is_2dp(self):
        rate = daily_rate(Decimal("20000"))
        assert rate.as_tuple().exponent == -2


class TestHourlyRate:
    def test_hourly_rate_uses_21_71_and_8_hours(self):
        base = Decimal("21710")
        assert hourly_rate(base) == Decimal("125.00")

    def test_zero_base_is_zero(self):
        assert hourly_rate(Decimal("0")) == Decimal("0.00")


class TestOvertimePay:
    def test_workday_overtime_1_5(self):
        """工作日加班 8 小时 × 125 时薪 × 1.5 = 1500"""
        assert overtime_pay(Decimal("8"), OVERTIME_MULTIPLIERS["workday"], Decimal("125.00")) == Decimal("1500.00")

    def test_restday_overtime_2(self):
        assert overtime_pay(Decimal("8"), OVERTIME_MULTIPLIERS["restday"], Decimal("125.00")) == Decimal("2000.00")

    def test_holiday_overtime_3(self):
        assert overtime_pay(Decimal("8"), OVERTIME_MULTIPLIERS["holiday"], Decimal("125.00")) == Decimal("3000.00")

    def test_unknown_type_raises(self):
        """传入非数字倍率必须抛 ValueError（可读错误），而非 decimal 底层异常。"""
        with pytest.raises(ValueError):
            overtime_pay(Decimal("8"), "makeup", Decimal("125.00"))

    def test_negative_multiplier_raises(self):
        with pytest.raises(ValueError):
            overtime_pay(Decimal("8"), Decimal("-1"), Decimal("125.00"))


class TestAbsentDeduction:
    def test_two_day_absence_deducts_two_days(self):
        from app.services.payroll_basis import absent_deduction

        # 21710 / 21.71 = 1000/天，缺勤 2 天
        assert absent_deduction(Decimal("21710"), 2) == Decimal("2000.00")

    def test_zero_absence_is_zero(self):
        from app.services.payroll_basis import absent_deduction

        assert absent_deduction(Decimal("21710"), 0) == Decimal("0.00")