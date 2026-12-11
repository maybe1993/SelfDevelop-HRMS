"""考勤数据 → 薪资公式字段的聚合。

对应 IDEA.md「算薪联动考勤结果」。

这一层的错误最隐蔽：字段给错不会报错，只会安静地算出少发的工资。
所以每个字段的来源和口径都写清楚，且单位统一（天/分钟/系数）。

关键口径（用户已确认）：
- 月工作日统一 21.75（2026-10-06 用户更新：单一基数，不再区分 21.71/21.75）
- 每日 8 小时 → 算日薪、时薪；加班费基数同为 21.75
- 加班 1.5 / 2 / 3 倍 → 工作日 / 休息日 / 法定节假日
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.services.payroll_basis import DAILY_WORK_HOURS, MONTHLY_SALARY_DAYS, OVERTIME_MULTIPLIERS, STANDARD_WORKDAYS
from app.services.payroll_overtime_compensation import compensation
from app.services.payroll_insurance import (
    PayrollBasisError, Workload, daily_rate, hourly_rate, overtime_pay,
    proration_factor,
)
from app.services.payroll_dst_attendance import FixedSalaryTotals, combine, contribution, day_fraction, fixed_minutes


def period_bounds(period: str) -> tuple[date, date]:
    """'2026-10' → (2026-10-01, 2026-10-31)。"""
    year, month = period.split("-")
    y, m = int(year), int(month)
    if not 1 <= m <= 12:
        raise PayrollBasisError(f"期间格式非法：{period}")
    last = calendar.monthrange(y, m)[1]
    return date(y, m, 1), date(y, m, last)


@dataclass
class MonthlyAttendance:
    """某员工某月的考勤汇总（从 daily_attendance 聚合）。"""

    standard_minutes: int = 0
    actual_minutes: int = 0
    workday_ot_minutes: int = 0
    restday_ot_minutes: int = 0
    holiday_ot_minutes: int = 0
    late_minutes: int = 0
    early_leave_minutes: int = 0
    leave_minutes: int = 0
    absent_days: int = 0
    absent_minutes: int = 0
    confirmed_absent_days: Decimal = Decimal('0')
    missing_punch_days: int = 0
    # 有排班的计薪天数（排除无排班的休息日）
    scheduled_days: int = 0
    days_with_record: int = 0
    fixed_salary: FixedSalaryTotals | None = None

    @property
    def total_ot_minutes(self) -> int:
        return (
            self.workday_ot_minutes
            + self.restday_ot_minutes
            + self.holiday_ot_minutes
        )


def aggregate_attendance(rows) -> MonthlyAttendance:
    """把日考勤行聚合成月度汇总。

    只统计**有排班**的天（standard_minutes > 0）作为计薪天数：
    休息日/节假日没有排班，不该被算成缺勤。
    """
    rows = list(rows)
    needs_fixed = any(isinstance(getattr(row, 'normal_time_basis', None), dict) and
        ('policy' in row.normal_time_basis
         or 'planned_utc_intervals' in row.normal_time_basis) for row in rows)
    agg = MonthlyAttendance()
    fixed_parts, has_elapsed = [], False
    for r in rows:
        processed=getattr(r,'closing_result',None) or getattr(r,'public_result',None) or getattr(r,'exempt_result',None)
        if processed is not None or getattr(r,'exempt_basis',None) is not None or getattr(r,'public_basis',None) is not None:
            from app.services.exempt_attendance_result import invalid
            if invalid(r):raise PayrollBasisError('处理后的考勤结果无法核对，请先重算考勤再试算工资')
        # 调用方先核对当前启用方案；有豁免结果时统一采用，不能混用原请假或原异常。
        def value(key):
            return processed[key] if processed is not None else getattr(r,key)
        agg.days_with_record += 1
        agg.actual_minutes += int(value('actual_minutes') or 0)
        choice = compensation(r)
        if choice is None or choice['pay_mode'] == 'ot_pay':
            agg.workday_ot_minutes += int(r.workday_ot_minutes or 0)
            agg.restday_ot_minutes += int(r.restday_ot_minutes or 0)
            agg.holiday_ot_minutes += int(r.holiday_ot_minutes or 0)
        agg.late_minutes += int(value('late_minutes') or 0)
        agg.early_leave_minutes += int(value('early_leave_minutes') or 0)
        agg.leave_minutes += int(value('leave_minutes') or 0)
        if value('is_absent') and (not value('is_missing_punch') or getattr(r,'closing_result',None) is not None):
            if getattr(r,'closing_result',None) is not None:
                scheduled=int(value('standard_minutes') or 0)
                fraction=Decimal(processed['absent_minutes'])/Decimal(scheduled) if scheduled else Decimal(0)
                agg.absent_days += fraction
                agg.confirmed_absent_days += fraction
                agg.absent_minutes += processed['absent_minutes']
            else:
                agg.absent_days += 1
        if value('is_missing_punch'):
            agg.missing_punch_days += 1
        # standard_minutes > 0 表示当天有排班（工作日/休息日排班）
        if int(value('standard_minutes') or 0) > 0:
            agg.scheduled_days += 1
            agg.standard_minutes += int(value('standard_minutes') or 0)
        if needs_fixed:
            standard, actual = int(value('standard_minutes') or 0), int(value('actual_minutes') or 0)
            fraction = day_fraction(r, standard, actual)
            has_elapsed = has_elapsed or fraction is not None
            absent = int(processed.get('absent_minutes', 0)) if getattr(r, 'closing_result', None) is not None else 0
            legacy_days = Decimal(1) if standard else Decimal(0)
            if standard and value('is_absent') and (not value('is_missing_punch') or getattr(r,'closing_result',None) is not None):
                legacy_days -= Decimal(absent)/standard if getattr(r,'closing_result',None) is not None else Decimal(1)
            fixed_parts.append(contribution(standard, actual, fraction, legacy_days, absent,
                absent+int(value('leave_minutes') or 0)+int(value('late_minutes') or 0)+int(value('early_leave_minutes') or 0)))
    if has_elapsed:
        agg.fixed_salary = combine(fixed_parts)
    return agg


def build_payroll_fields(
    *,
    profile,
    attendance: MonthlyAttendance,
    period: str,
    standard_workdays: Decimal = STANDARD_WORKDAYS,
    daily_work_hours: Decimal = DAILY_WORK_HOURS,
    monthly_salary_days: Decimal = MONTHLY_SALARY_DAYS,
    si_employee: Decimal = Decimal("0"),
    hf_employee: Decimal = Decimal("0"),
    employed_days: int | None = None,
) -> dict:
    """构造公式可见的完整字段集。

    所有字段都必须给值（表达式引擎对未定义变量 fail-closed），
    缺失一律显式给 0。
    """
    _, period_end = period_bounds(period)
    calendar_days = period_end.day

    monthly = Decimal(str(profile.monthly_salary)) if profile.monthly_salary else Decimal("0")
    annual = Decimal(str(profile.annual_salary)) if profile.annual_salary else Decimal("0")

    # 年薪折月发（用户确认：50% 月摊 + 50% 年底）
    ratio_value = profile.monthly_payout_ratio
    ratio = Decimal("1") if ratio_value is None else Decimal(str(ratio_value))
    if monthly <= 0 and annual > 0:
        from app.services.payroll_insurance import annual_to_monthly

        monthly = annual_to_monthly(
            annual, profile.annual_payout_mode or "monthly", ratio
        )

    d_rate = daily_rate(monthly, standard_workdays) if monthly > 0 else Decimal("0")
    # 时薪与加班费同基数 21.75（单基数口径）
    h_rate = (
        hourly_rate(monthly, standard_workdays, daily_work_hours)
        if monthly > 0
        else Decimal("0")
    )

    ot = overtime_pay(
        hourly=h_rate,
        workday_minutes=attendance.workday_ot_minutes,
        restday_minutes=attendance.restday_ot_minutes,
        holiday_minutes=attendance.holiday_ot_minutes,
        workday_rate=OVERTIME_MULTIPLIERS["workday"],
        restday_rate=OVERTIME_MULTIPLIERS["restday"],
        holiday_rate=OVERTIME_MULTIPLIERS["holiday"],
    )

    # 应出勤天数：优先用实际有排班的天数，无考勤记录时退回月工作日
    standard_days = Decimal(attendance.scheduled_days) if attendance.scheduled_days else standard_workdays

    workload = Workload(
        work_date=period_end,
        standard_workdays=standard_workdays,
        daily_work_hours=daily_work_hours,
        actual_work_minutes=fixed_minutes(attendance),
        standard_minutes=attendance.standard_minutes,
        employed_days=employed_days if employed_days is not None else calendar_days,
        calendar_days=calendar_days,
    )
    factor = proration_factor(workload)

    minutes_per_day = Decimal(daily_work_hours) * Decimal(60)

    return {
        # 薪资档案
        "base_salary": monthly,
        "annual_salary": annual,
        "annual_payment": Decimal('0'),
        "annual_prior_repayment": Decimal('0'),
        "annual_recovery_refund": Decimal('0'),
        "annual_monthly_basis": Decimal('0'),
        "piecework_pay": Decimal('0'),
        "sick_leave_adjustment": Decimal('0'),
        "position_salary": Decimal("0"),
        "meal_allowance": Decimal("0"),
        "performance_bonus": Decimal("0"),
        # 口径参数
        "standard_workdays": standard_workdays,
        "daily_work_hours": daily_work_hours,
        "monthly_salary_days": monthly_salary_days,
        "workday_ot_rate": OVERTIME_MULTIPLIERS["workday"],
        "restday_ot_rate": OVERTIME_MULTIPLIERS["restday"],
        "holiday_ot_rate": OVERTIME_MULTIPLIERS["holiday"],
        # 考勤（分钟）
        "standard_minutes": Decimal(attendance.standard_minutes),
        "actual_minutes": Decimal(attendance.actual_minutes),
        "workday_ot_minutes": Decimal(attendance.workday_ot_minutes),
        "restday_ot_minutes": Decimal(attendance.restday_ot_minutes),
        "holiday_ot_minutes": Decimal(attendance.holiday_ot_minutes),
        "total_ot_minutes": Decimal(attendance.total_ot_minutes),
        "comprehensive_overtime_minutes": Decimal(0),
        "late_minutes": Decimal(attendance.late_minutes),
        "early_leave_minutes": Decimal(attendance.early_leave_minutes),
        "leave_minutes": Decimal(attendance.leave_minutes),
        # 考勤（天）
        "standard_days": standard_days,
        "actual_days": (
            attendance.fixed_salary.days if attendance.fixed_salary is not None else
            Decimal(attendance.scheduled_days - attendance.absent_days)
            if attendance.scheduled_days
            else standard_workdays
        ),
        "absent_days": Decimal(attendance.absent_days),
        "absent_minutes": Decimal(attendance.absent_minutes),
        "missing_punch_days": Decimal(attendance.missing_punch_days),
        # 在册与折算
        "employed_days": Decimal(employed_days if employed_days is not None else calendar_days),
        "calendar_days": Decimal(calendar_days),
        "attendance_factor": factor,
        # 派生：日薪、时薪、加班费
        "daily_rate": d_rate,
        "hourly_rate": h_rate,
        "workday_ot_pay": ot["workday"],
        "restday_ot_pay": ot["restday"],
        "holiday_ot_pay": ot["holiday"],
        "total_ot_pay": ot["total"],
        # 社保公积金
        "si_employee": si_employee,
        "hf_employee": hf_employee,
        "si_employer": Decimal("0"),
        "hf_employer": Decimal("0"),
        "si_base": Decimal("0"),
        "hf_base": Decimal("0"),
    }
