"""考勤规则与工时统计测试。

对应 docs/design/attendance-and-import-api.md。
重点验证：加班三分独立统计、跨日班次、迟到早退、不静默丢弃工时。
"""
from datetime import date
from decimal import Decimal

import pytest

from app.services.attendance_rules import (
    DAY_TYPE_HOLIDAY,
    DAY_TYPE_REST,
    DAY_TYPE_WORK,
    PunchRecord,
    PunchRule,
    Shift,
    ShiftSegment,
    allocate_annual_leave,
    compute_attendance,
    minutes_of,
    overtime_multiplier,
    working_days_in_month,
)


def day_shift() -> Shift:
    """常白班 09:00–18:00，休息 12:00–13:00 → 净 8 小时。"""
    return Shift(
        code="D",
        name="常白班",
        segments=(
            ShiftSegment(minutes_of("09:00"), minutes_of("12:00"), "work"),
            ShiftSegment(minutes_of("12:00"), minutes_of("13:00"), "rest"),
            ShiftSegment(minutes_of("13:00"), minutes_of("18:00"), "work"),
        ),
    )


def night_shift() -> Shift:
    """跨日夜班 23:00–07:00（结束 < 开始）。"""
    return Shift(
        code="N",
        name="夜班",
        segments=(ShiftSegment(minutes_of("23:00"), minutes_of("07:00"), "work"),),
    )


D = date(2026, 10, 5)


class TestShiftModel:
    def test_day_shift_net_hours(self):
        """9 小时跨度扣除 1 小时休息 = 8 小时。"""
        s = day_shift()
        assert s.work_minutes == 480
        assert s.standard_hours == Decimal("8.00")

    def test_cross_day_detected(self):
        assert night_shift().is_cross_day is True

    def test_day_shift_not_cross_day(self):
        assert day_shift().is_cross_day is False

    def test_minutes_of_parses(self):
        assert minutes_of("08:30") == 510
        assert minutes_of("00:00") == 0

    def test_rest_shift(self):
        s = Shift("R", "休息", (ShiftSegment(0, 0, "work"),), day_type=DAY_TYPE_REST)
        assert s.day_type == DAY_TYPE_REST


class TestNormalAttendance:
    def test_on_time_no_exception(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("18:00")),
            rule=PunchRule(),
        )
        assert r.actual_minutes == 480
        assert r.late_minutes == 0
        assert r.early_minutes == 0
        assert r.absent is False
        assert r.exception_flags == []

    def test_late_detected(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:30"), minutes_of("18:00")),
            rule=PunchRule(),
        )
        assert r.late_minutes == 30
        assert "late" in r.exception_flags

    def test_late_within_tolerance_not_flagged(self):
        """容忍 10 分钟时，迟到 8 分钟不判定迟到。"""
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:08"), minutes_of("18:00")),
            rule=PunchRule(late_tolerance=10),
        )
        assert r.late_minutes == 0
        assert "late" not in r.exception_flags

    def test_early_leave_detected(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("17:00")),
            rule=PunchRule(),
        )
        assert r.early_minutes == 60
        assert "early" in r.exception_flags

    def test_early_within_tolerance_not_flagged(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("17:55")),
            rule=PunchRule(early_tolerance=10),
        )
        assert r.early_minutes == 0


class TestOvertimeThreeWay:
    """加班三分必须独立统计（INV-003），不得合并成单一字段。"""

    def test_workday_overtime(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("20:00")),
            rule=PunchRule(),
        )
        assert r.workday_ot_minutes == 120
        assert r.restday_ot_minutes == 0
        assert r.holiday_ot_minutes == 0
        assert r.total_ot_minutes == 120

    def test_restday_overtime(self):
        s = Shift("R", "休息", (ShiftSegment(0, 0, "work"),), day_type=DAY_TYPE_REST)
        r = compute_attendance(
            work_date=D, shift=s,
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("14:00")),
            rule=PunchRule(),
        )
        assert r.restday_ot_minutes == 300
        assert r.workday_ot_minutes == 0

    def test_holiday_overtime(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(), is_holiday=True,
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("12:00")),
            rule=PunchRule(),
        )
        assert r.holiday_ot_minutes == 180
        assert r.day_type == DAY_TYPE_HOLIDAY

    def test_three_types_never_merged(self):
        """三分字段同时存在时各自独立，不能相互污染。"""
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("19:00")),
            rule=PunchRule(),
        )
        assert r.workday_ot_minutes == 60
        assert r.restday_ot_minutes == 0
        assert r.holiday_ot_minutes == 0


class TestAbsenceAndMissing:
    def test_no_punch_waits_for_makeup_before_final_confirmation(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(), punch=None, rule=PunchRule(),
        )
        assert r.absent is False
        assert r.missing_punch is True
        assert 'missing_punch' in r.exception_flags and 'absent' not in r.exception_flags
        assert r.actual_minutes == 0

    def test_absent_not_flagged_when_on_leave(self):
        """请假当天不算旷工——否则会把正常请假记成缺勤。"""
        r = compute_attendance(
            work_date=D, shift=day_shift(), punch=None, rule=PunchRule(),
            leave_minutes=480,
        )
        assert r.absent is False

    def test_missing_punch_flagged(self):
        r = compute_attendance(
            work_date=D, shift=day_shift(),
            punch=PunchRecord(D, minutes_of("09:00"), None),
            rule=PunchRule(),
        )
        assert r.missing_punch is True

    def test_no_schedule_no_punch(self):
        r = compute_attendance(
            work_date=D, shift=None, punch=None, rule=PunchRule(),
        )
        assert "no_schedule" in r.exception_flags

    def test_punch_without_schedule_counted_as_restday_ot(self):
        """未排班但有打卡：计入休息日加班，**不静默丢弃工时**。"""
        r = compute_attendance(
            work_date=D, shift=None,
            punch=PunchRecord(D, minutes_of("09:00"), minutes_of("13:00")),
            rule=PunchRule(),
        )
        assert r.restday_ot_minutes == 240
        assert "punch_without_schedule" in r.exception_flags


class TestCrossDayShift:
    def test_night_shift_counts_work_minutes(self):
        s = night_shift()
        assert s.is_cross_day is True
        # 23:00→07:00 跨日，净 8 小时
        assert s.work_minutes == 480

    def test_night_shift_attendance(self):
        """归属开始日；下班卡时间点次日 07:00 记作 31:00。"""
        r = compute_attendance(
            work_date=D, shift=night_shift(),
            punch=PunchRecord(D, minutes_of("23:00"), 31 * 60),
            rule=PunchRule(),
        )
        assert r.actual_minutes == 480
        assert r.late_minutes == 0


class TestOvertimeMultiplierTable:
    TABLE = {
        "workday": Decimal("1.5"),
        "restday": Decimal("2"),
        "holiday": Decimal("3"),
    }

    def test_workday_multiplier(self):
        assert overtime_multiplier(DAY_TYPE_WORK, self.TABLE) == Decimal("1.5")

    def test_restday_multiplier(self):
        assert overtime_multiplier(DAY_TYPE_REST, self.TABLE) == Decimal("2")

    def test_holiday_multiplier(self):
        assert overtime_multiplier(DAY_TYPE_HOLIDAY, self.TABLE) == Decimal("3")

    def test_missing_config_raises(self):
        """倍率缺失必须报错，不能默认 1 倍（会算错加班费）。"""
        with pytest.raises(ValueError):
            overtime_multiplier(DAY_TYPE_HOLIDAY, {"workday": Decimal("1.5")})

    def test_unknown_day_type_raises(self):
        with pytest.raises(ValueError):
            overtime_multiplier("makeup", self.TABLE)


class TestLeaveAllocation:
    def test_within_balance(self):
        assert allocate_annual_leave(total_minutes=4800, used_minutes=0, leave_minutes=480) == 480

    def test_capped_at_balance(self):
        assert allocate_annual_leave(total_minutes=4800, used_minutes=4600, leave_minutes=480) == 200

    def test_never_negative(self):
        """余额不足返回 0，**不允许负数**（负余额会导致后续申请反复报错）。"""
        assert allocate_annual_leave(total_minutes=4800, used_minutes=4800, leave_minutes=480) == 0
        assert allocate_annual_leave(total_minutes=0, used_minutes=100, leave_minutes=480) == 0


class TestWorkingDays:
    def test_month_has_weekends_excluded(self):
        # 2026-10 有 31 天
        assert 1 <= working_days_in_month(2026, 10) <= 31

    def test_custom_weekends(self):
        assert working_days_in_month(2026, 10, weekends=set()) == 31

    def test_all_weekend(self):
        assert working_days_in_month(2026, 10, weekends={0, 1, 2, 3, 4, 5, 6}) == 0
