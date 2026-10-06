"""考勤 → 薪资字段聚合测试。

这一层错了不会报错，只会**安静地算错工资**，所以每个口径都要锁定。
"""
from dataclasses import dataclass
from decimal import Decimal as D

import pytest

from app.services.payroll_calc import FIELD_SPECS, SalaryItem, run_payroll
from app.services.payroll_inputs import (
    MonthlyAttendance, aggregate_attendance, build_payroll_fields, period_bounds,
)


@dataclass
class Profile:
    monthly_salary: object = D("20000")
    annual_salary: object = None
    annual_payout_mode: str = "monthly"
    monthly_payout_ratio: object = D("1.0")


@dataclass
class DayRow:
    """模拟 daily_attendance 行。

    分钟类字段标 |None 是刻意的：DB 中它们可空，
    聚合逻辑必须容忍 None 而不是崩掉。
    """

    standard_minutes: int | None = 480
    actual_minutes: int | None = 480
    workday_ot_minutes: int | None = 0
    restday_ot_minutes: int | None = 0
    holiday_ot_minutes: int | None = 0
    late_minutes: int | None = 0
    early_leave_minutes: int | None = 0
    leave_minutes: int | None = 0
    is_absent: bool = False
    is_missing_punch: bool = False


def workday(n, **kw):
    return [DayRow(**kw) for _ in range(n)]


class TestPeriodBounds:
    def test_31_day_month(self):
        start, end = period_bounds("2026-10")
        assert start.isoformat() == "2026-10-01"
        assert end.isoformat() == "2026-10-31"

    def test_february_non_leap(self):
        assert period_bounds("2026-02")[1].day == 28

    def test_february_leap(self):
        assert period_bounds("2024-02")[1].day == 29

    def test_april_30_days(self):
        assert period_bounds("2026-04")[1].day == 30

    def test_invalid_month(self):
        from app.services.payroll_insurance import PayrollBasisError
        with pytest.raises(PayrollBasisError):
            period_bounds("2026-13")


class TestAggregate:
    def test_sums_minutes(self):
        agg = aggregate_attendance(workday(20, actual_minutes=480))
        assert agg.actual_minutes == 9600

    def test_sums_overtime_three_ways(self):
        rows = [
            DayRow(workday_ot_minutes=60),
            DayRow(restday_ot_minutes=120),
            DayRow(holiday_ot_minutes=180),
        ]
        agg = aggregate_attendance(rows)
        assert agg.total_ot_minutes == 360

    def test_counts_scheduled_days(self):
        agg = aggregate_attendance(workday(22))
        assert agg.scheduled_days == 22

    def test_rest_day_not_counted_as_scheduled(self):
        """无排班的休息日不该被算成计薪天数。"""
        agg = aggregate_attendance([
            DayRow(standard_minutes=0, actual_minutes=480, restday_ot_minutes=480),
        ])
        assert agg.scheduled_days == 0
        assert agg.restday_ot_minutes == 480

    def test_counts_absent_and_missing(self):
        agg = aggregate_attendance([
            DayRow(is_absent=True), DayRow(is_missing_punch=True),
        ])
        assert agg.absent_days == 1
        assert agg.missing_punch_days == 1

    def test_empty(self):
        agg = aggregate_attendance([])
        assert agg.scheduled_days == 0
        assert agg.total_ot_minutes == 0

    def test_none_values_safe(self):
        """DB 里 nullable 字段可能是 None，聚合不能崩。"""
        agg = aggregate_attendance([DayRow(actual_minutes=None,
                                           workday_ot_minutes=None,
                                           standard_minutes=None)])
        assert agg.actual_minutes == 0
        assert agg.scheduled_days == 0


class TestBuildFields:
    def test_all_field_specs_present(self):
        """公式可见字段必须在白名单登记，否则引用会被拒。"""
        f = build_payroll_fields(
            profile=Profile(), attendance=MonthlyAttendance(scheduled_days=22), period="2026-10"
        )
        unknown = set(f) - set(FIELD_SPECS)
        assert not unknown, f"字段未在白名单登记：{unknown}"

    def test_monthly_salary_direct(self):
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["base_salary"] == D("20000")

    def test_annual_converted_to_monthly(self):
        """年薪 24 万 → 月薪 2 万（用户确认口径）。"""
        f = build_payroll_fields(
            profile=Profile(monthly_salary=None, annual_salary=D("240000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["base_salary"] == D("20000.00")

    def test_annual_50_percent_monthly(self):
        """年薪 50% 月摊 + 50% 年底（用户确认口径）。"""
        f = build_payroll_fields(
            profile=Profile(monthly_salary=None, annual_salary=D("240000"),
                            annual_payout_mode="bimonthly", monthly_payout_ratio=D("0.5")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["base_salary"] == D("10000.00")

    def test_different_annual_different_pay(self):
        """年薪逐人不同 → 月薪必须不同。"""
        a = build_payroll_fields(
            profile=Profile(monthly_salary=None, annual_salary=D("240000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        b = build_payroll_fields(
            profile=Profile(monthly_salary=None, annual_salary=D("360000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert a["base_salary"] != b["base_salary"]

    def test_daily_rate_21_71(self):
        """20000 ÷ 21.75 = 919.54... → 量化到分。

        断言必须对齐量化口径：daily_rate 返回分位量化值，
        裸除法是 28 位有效数字，两者永不相等。
        """
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["daily_rate"] == (D("20000") / D("21.75")).quantize(D("0.01"))

    def test_hourly_rate(self):
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        expected = (D("20000") / D("21.75") / D("8")).quantize(D("0.01"))
        assert f["hourly_rate"] == expected

    def test_overtime_pay_computed(self):
        """时薪 × 分钟 × 倍率。"""
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22,
                                         workday_ot_minutes=60),
            period="2026-10")
        assert f["workday_ot_pay"] > 0
        assert f["total_ot_pay"] == f["workday_ot_pay"]

    def test_holiday_ot_rate_three(self):
        """法定加班倍率 3，工作日 1.5 → 同分钟金额为 2 倍。

        注意不能断言严格相等：时薪已量化到分（如 115.15），
        再乘倍率后各自舍入，172.725→172.73 而 345.45 正好，
        严格 2 倍关系会差 1 分以内。故用容差断言。
        """
        holiday = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22,
                                         holiday_ot_minutes=60),
            period="2026-10")
        workday = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22,
                                         workday_ot_minutes=60),
            period="2026-10")
        assert abs(
            holiday["holiday_ot_pay"] - workday["workday_ot_pay"] * 2
        ) <= D("0.01")

    def test_no_overtime_no_pay(self):
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["total_ot_pay"] == D("0.00")

    def test_calendar_days_october(self):
        f = build_payroll_fields(
            profile=Profile(), attendance=MonthlyAttendance(scheduled_days=22),
            period="2026-10")
        assert f["calendar_days"] == D("31")
        assert f["employed_days"] == D("31")

    def test_partial_month_employment(self):
        """月中入职：在册 16 天，折算系数应小于 1。"""
        f = build_payroll_fields(
            profile=Profile(), attendance=MonthlyAttendance(scheduled_days=22),
            period="2026-10", employed_days=16)
        assert f["employed_days"] == D("16")
        assert f["attendance_factor"] < 1

    def test_full_month_factor_one(self):
        f = build_payroll_fields(
            profile=Profile(), attendance=MonthlyAttendance(scheduled_days=22),
            period="2026-10", employed_days=31)
        assert f["attendance_factor"] == D("1.0000")

    def test_zero_salary_no_division_error(self):
        """月薪为 0 时不能除零。"""
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("0"), annual_salary=None),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["daily_rate"] == D("0")
        assert f["hourly_rate"] == D("0")

    def test_all_values_are_decimal(self):
        """金额字段必须全是 Decimal，混入 float 会丢精度。"""
        f = build_payroll_fields(
            profile=Profile(), attendance=MonthlyAttendance(scheduled_days=22),
            period="2026-10")
        for k, v in f.items():
            assert isinstance(v, D), f"字段 {k} 是 {type(v)}，应为 Decimal"

    def test_single_denominator_21_75(self):
        """用户 2026-10-06：单基数 21.75，日/时薪与加班费共用。"""
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("21750")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        assert f["standard_workdays"] == D("21.75")
        assert f["monthly_salary_days"] == D("21.75")


class TestFormulaIntegration:
    """字段接入公式：加班费公式能真正算出钱。"""

    def test_overtime_formula_uses_derived_field(self):
        items = [
            SalaryItem(code="OT", name="加班费", formula="total_ot_pay",
                       item_type="income", calc_order=10),
        ]
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22, workday_ot_minutes=60),
            period="2026-10")
        s = run_payroll(items, f)
        assert s.gross_pay == f["total_ot_pay"]
        assert s.gross_pay > 0

    def test_daily_rate_formula(self):
        """按日薪 × 出勤天数算基本工资。"""
        items = [
            SalaryItem(code="BASE", name="基本工资",
                       formula="daily_rate * actual_days", item_type="income"),
        ]
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("21750")),
            attendance=MonthlyAttendance(scheduled_days=22), period="2026-10")
        s = run_payroll(items, f)
        # 21750/21.75 = 1000/天 × 22 天 = 22000
        assert s.gross_pay == D("22000.00")

    def test_attendance_factor_applied(self):
        """折算系数必须能被公式引用。"""
        items = [
            SalaryItem(code="BASE", name="基本工资",
                       formula="base_salary * attendance_factor", item_type="income"),
        ]
        f = build_payroll_fields(
            profile=Profile(monthly_salary=D("20000")),
            attendance=MonthlyAttendance(scheduled_days=22),
            period="2026-10", employed_days=16)
        s = run_payroll(items, f)
        assert s.gross_pay == D("20000") * f["attendance_factor"]
        assert s.gross_pay < D("20000")