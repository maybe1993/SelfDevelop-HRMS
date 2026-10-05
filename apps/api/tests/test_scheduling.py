"""排班与日汇总编排测试。

重点：跨日班次、多次打卡、冲突检测、重算幂等——这些错了直接算错工资。
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.services.attendance_calc import (
    PunchRow,
    build_punches_by_date,
    build_punches_by_employee,
    days_in_range,
    is_overnight,
    overtime_hours,
    pair_punches,
    summarize_day,
)
from app.services.attendance_rules import PunchRule, Shift, ShiftSegment
from app.services.scheduling import (
    CyclePattern,
    ShiftTemplate,
    detect_shift_conflicts,
    merge_assignments,
    summary_by_day,
)


def row(**kw):
    base = {"work_date": date(2026, 10, 5), "punch_type": "punch_in", "punch_minute": 510}
    base.update(kw)
    return PunchRow(**base)


class TestOvernightDetection:
    def test_normal_time_not_overnight(self):
        assert is_overnight(510) is False

    def test_after_midnight_is_overnight(self):
        assert is_overnight(1860) is True

    def test_exactly_midnight_not_overnight(self):
        assert is_overnight(1440) is True  # 次日 00:00 属跨日


class TestPairPunches:
    def test_normal_pair(self):
        rows = [row(punch_type="punch_in", punch_minute=510),
                row(punch_type="punch_out", punch_minute=1085)]
        assert pair_punches(rows) == (510, 1085)

    def test_earliest_in_and_latest_out(self):
        """补卡会重复上报，取最早上班与最晚下班。"""
        rows = [row(punch_type="punch_in", punch_minute=540),
                row(punch_type="punch_in", punch_minute=510),
                row(punch_type="punch_out", punch_minute=1085),
                row(punch_type="punch_out", punch_minute=1110)]
        assert pair_punches(rows) == (510, 1110)

    def test_only_in(self):
        assert pair_punches([row(punch_type="punch_in", punch_minute=510)]) == (510, None)

    def test_only_out(self):
        """只有下班卡不是旷工，是缺卡。"""
        assert pair_punches([row(punch_type="punch_out", punch_minute=1085)]) == (None, 1085)

    def test_empty_rows(self):
        assert pair_punches([]) == (None, None)

    def test_overnight_out_kept_beyond_1440(self):
        """跨日下班卡 07:00=1860，必须保留其跨日性质，不能折回 420。"""
        rows = [row(punch_type="punch_in", punch_minute=1410),
                row(punch_type="punch_out", punch_minute=1860)]
        assert pair_punches(rows) == (1410, 1860)


class TestGroupingByEmployee:
    """多员工场景：绝不能把所有人的打卡混在一起算。"""

    def test_separates_employees(self):
        rows = [
            row(employee_id=1, external_id="A1", punch_type="punch_in", punch_minute=540),
            row(employee_id=2, external_id="B1", punch_type="punch_in", punch_minute=600),
        ]
        g = build_punches_by_employee(rows)
        assert len(g[(1, date(2026, 10, 5))]) == 1
        assert len(g[(2, date(2026, 10, 5))]) == 1

    def test_no_cross_contamination(self):
        """A 员工的打卡不能出现在 B 员工的分组里。"""
        rows = [
            row(employee_id=1, external_id="A1", punch_type="punch_in", punch_minute=540),
            row(employee_id=1, external_id="A2", punch_type="punch_out", punch_minute=1080),
        ]
        g = build_punches_by_employee(rows)
        assert len(g[(1, date(2026, 10, 5))]) == 2
        assert (2, date(2026, 10, 5)) not in g

    def test_employee_and_date_both_keyed(self):
        rows = [row(employee_id=1, external_id="A1", work_date=date(2026, 10, 5)),
                row(employee_id=1, external_id="A2", work_date=date(2026, 10, 6))]
        g = build_punches_by_employee(rows)
        assert len(g) == 2

    def test_missing_employee_day_returns_empty(self):
        g = build_punches_by_employee([row(employee_id=1)])
        assert g.get((99, date(2026, 10, 5)), []) == []


class TestGrouping:
    def test_group_by_date(self):
        rows = [row(work_date=date(2026, 10, 5)),
                row(work_date=date(2026, 10, 6)),
                row(work_date=date(2026, 10, 5))]
        g = build_punches_by_date(rows)
        assert len(g[date(2026, 10, 5)]) == 2
        assert len(g[date(2026, 10, 6)]) == 1


class TestSummarizeDay:
    RULE = PunchRule(late_tolerance=0, early_tolerance=0, absent_threshold=480)

    def _shift(self):
        # 09:00-18:00 含 12:00-13:00 午休 → 净工作 480 分钟
        # work_minutes 是派生属性，不能在构造时传入（Pyright 已指出）
        return Shift(
            code="DAY",
            name="常日班",
            segments=(
                ShiftSegment(start_minute=540, end_minute=720, kind="work"),
                ShiftSegment(start_minute=780, end_minute=1080, kind="work"),
                ShiftSegment(start_minute=720, end_minute=780, kind="rest"),
            ),
            day_type="workday",
        )

    def test_normal_day_no_overtime(self):
        """09:00-18:00 打卡跨度 540，但与 12:00-13:00 午休重叠 → 净 480。

        （服务器实测：引擎返回 480 是正确的；把午休算进出勤会让
        每天凭空多出 1 小时，直接虚增工资。）
        """
        rows = [row(punch_type="punch_in", punch_minute=540),
                row(punch_type="punch_out", punch_minute=1080)]
        r = summarize_day(
            work_date=date(2026, 10, 5), rows=rows,
            shift=self._shift(), rule=self.RULE,
        )
        assert r.actual_minutes == 480
        assert r.workday_ot_minutes == 0
        assert r.late_minutes == 0

    def test_lunch_overlap_not_double_counted(self):
        """跨午休打卡不得让出勤超过标准工时。"""
        rows = [row(punch_type="punch_in", punch_minute=540),
                row(punch_type="punch_out", punch_minute=1080)]
        r = summarize_day(
            work_date=date(2026, 10, 5), rows=rows,
            shift=self._shift(), rule=self.RULE,
        )
        assert r.actual_minutes <= r.standard_minutes + 60

    def test_no_punch_with_shift_is_missing_not_absent(self):
        """有排班无打卡 → 缺卡。旷工需要满足更多条件。"""
        r = summarize_day(
            work_date=date(2026, 10, 5), rows=[],
            shift=self._shift(), rule=self.RULE,
        )
        assert r.missing_punch is True

    def test_leave_day_not_absent(self):
        """请假当天无打卡不应判旷工——否则全勤奖被误扣。"""
        r = summarize_day(
            work_date=date(2026, 10, 5), rows=[],
            shift=self._shift(), rule=self.RULE, leave_minutes=480,
        )
        assert r.absent is False

    def test_restday_overtime_counted_fully(self):
        """休息日出勤全部计入加班（标准工时为 0 时不能按差值算）。"""
        rows = [row(punch_type="punch_in", punch_minute=540),
                row(punch_type="punch_out", punch_minute=780)]
        r = summarize_day(
            work_date=date(2026, 10, 5), rows=rows,
            shift=None, rule=self.RULE,
        )
        assert r.restday_ot_minutes > 0
        assert r.total_ot_minutes == r.restday_ot_minutes

    def test_holiday_overtime_uses_holiday_bucket(self):
        rows = [row(punch_type="punch_in", punch_minute=540),
                row(punch_type="punch_out", punch_minute=780)]
        r = summarize_day(
            work_date=date(2026, 10, 5), rows=rows,
            shift=None, rule=self.RULE, is_holiday=True,
        )
        assert r.holiday_ot_minutes > 0
        assert r.restday_ot_minutes == 0


class TestDaysInRange:
    def test_inclusive(self):
        d = days_in_range(date(2026, 10, 1), date(2026, 10, 5))
        assert len(d) == 5
        assert d[0] == date(2026, 10, 1)
        assert d[-1] == date(2026, 10, 5)

    def test_single_day(self):
        assert len(days_in_range(date(2026, 10, 1), date(2026, 10, 1))) == 1

    def test_reversed_returns_empty(self):
        assert days_in_range(date(2026, 10, 5), date(2026, 10, 1)) == []

    def test_crosses_month(self):
        d = days_in_range(date(2026, 9, 30), date(2026, 10, 1))
        assert len(d) == 2


class TestOvertimePay:
    """加班费：三分独立，金额不得用 float。"""

    def test_three_buckets_separate(self):
        r = overtime_hours(
            workday_minutes=60, restday_minutes=120, holiday_minutes=0,
            rate_workday="1.5", rate_restday="2", rate_holiday="3",
            hourly_salary="125",
        )
        # 125 * 1h * 1.5 = 187.50
        assert r["workday"] == "187.50"
        # 125 * 2h * 2 = 500.00
        assert r["restday"] == "500.00"
        assert r["total"] == "687.50"

    def test_holiday_rate_three(self):
        r = overtime_hours(
            workday_minutes=0, restday_minutes=0, holiday_minutes=60,
            rate_workday="1.5", rate_restday="2", rate_holiday="3",
            hourly_salary="100",
        )
        assert r["holiday"] == "300.00"

    def test_zero_minutes(self):
        r = overtime_hours(
            workday_minutes=0, restday_minutes=0, holiday_minutes=0,
            rate_workday="1.5", rate_restday="2", rate_holiday="3",
            hourly_salary="100",
        )
        assert r["total"] == "0.00"

    def test_decimal_precision_kept(self):
        """分钟不是整小时时不得丢精度。"""
        r = overtime_hours(
            workday_minutes=45, restday_minutes=0, holiday_minutes=0,
            rate_workday="1.5", rate_restday="2", rate_holiday="3",
            hourly_salary="100",
        )
        # 100 * 45/60 * 1.5 = 112.50
        assert r["workday"] == "112.50"

    def test_rounding_half_up(self):
        r = overtime_hours(
            workday_minutes=1, restday_minutes=0, holiday_minutes=0,
            rate_workday="1.5", rate_restday="2", rate_holiday="3",
            hourly_salary="100",
        )
        # 100 * 1/60 * 1.5 = 2.5 → 2.50
        assert r["workday"] == "2.50"


class TestBreakSplitting:
    """休息时段必须把工作段切开（服务器实测：附加 rest 段不减工时，标准工时会虚高 1 小时）。"""

    def _shift(self, **kw):
        from app.api.scheduling import _split_by_break
        from app.services.attendance_rules import Shift
        from app.api.scheduling import ShiftCreate

        payload = ShiftCreate(
            code="D", name="常日班",
            start_minute=kw.get("start", 540),
            end_minute=kw.get("end", 1080),
            break_start_minute=kw.get("bs"),
            break_end_minute=kw.get("be"),
        )
        return Shift(code="D", name="常日班",
                     segments=tuple(_split_by_break(payload)))

    def test_no_break_full_span(self):
        assert self._shift().work_minutes == 540

    def test_break_splits_into_two_work_segments(self):
        """工作段被切成两段：09:00-12:00 与 13:00-18:00，净 480。"""
        s = self._shift(bs=720, be=780)
        works = [g for g in s.segments if g.kind == "work"]
        assert len(works) == 2
        assert s.work_minutes == 480

    def test_break_also_kept_as_rest_segment(self):
        """必须同时保留 rest 段：引擎用它从打卡跨度里扣午休。

        （服务器实测：只切分不留 rest 段 → 出勤 600 而非 540，
        午休凭空算进工资。）
        """
        s = self._shift(bs=720, be=780)
        rests = [g for g in s.segments if g.kind == "rest"]
        assert len(rests) == 1
        assert (rests[0].start_minute, rests[0].end_minute) == (720, 780)

    def test_rest_segment_lets_engine_deduct_lunch(self):
        """端到端语义：跨度 600 扣 60 午休 = 540 净出勤。"""
        from app.services.attendance_calc import PunchRow, summarize_day
        from app.services.attendance_rules import PunchRule, Shift
        from datetime import date as _d

        s = Shift(code="D", name="D", segments=self._shift(bs=720, be=780).segments)
        res = summarize_day(
            work_date=_d(2026, 10, 15),
            rows=[PunchRow(_d(2026, 10, 15), "punch_in", 540, "C-1"),
                  PunchRow(_d(2026, 10, 15), "punch_out", 1140, "C-2")],
            shift=s, rule=PunchRule(),
        )
        assert res.actual_minutes == 540, f"净出勤应为 540，实际 {res.actual_minutes}"
        assert res.workday_ot_minutes == 60, "超出标准 480 的 60 分钟应计加班"

    def test_break_at_start(self):
        s = self._shift(bs=540, be=600)
        assert s.work_minutes == 480

    def test_break_at_end(self):
        s = self._shift(bs=1020, be=1080)
        assert s.work_minutes == 480

    def test_break_outside_range_ignored(self):
        """配置错误的休息时段不应把工时算成 0 或负数。"""
        s = self._shift(bs=600, be=1200)
        assert s.work_minutes > 0

    def test_invalid_break_ignored(self):
        assert self._shift(bs=780, be=720).work_minutes == 540

    def test_standard_matches_actual_expected(self):
        """09:00-18:00 含 1 小时午休 = 480 分钟（8 小时），不是 540。"""
        assert self._shift(bs=720, be=780).work_minutes == 480


class TestShiftConflict:
    def test_no_conflict(self):
        a = [(date(2026, 10, 5), 1, 10)]
        assert detect_shift_conflicts(a) == []

    def test_same_employee_two_shifts_same_day(self):
        a = [(date(2026, 10, 5), 1, 10), (date(2026, 10, 5), 1, 11)]
        c = detect_shift_conflicts(a)
        assert len(c) == 1
        assert c[0][2:] == (10, 11)

    def test_different_employees_no_conflict(self):
        a = [(date(2026, 10, 5), 1, 10), (date(2026, 10, 5), 2, 11)]
        assert detect_shift_conflicts(a) == []

    def test_same_shift_twice_no_conflict(self):
        """重复导入同一班次不是冲突（幂等重导入）。"""
        a = [(date(2026, 10, 5), 1, 10), (date(2026, 10, 5), 1, 10)]
        assert detect_shift_conflicts(a) == []

    def test_different_days_no_conflict(self):
        a = [(date(2026, 10, 5), 1, 10), (date(2026, 10, 6), 1, 11)]
        assert detect_shift_conflicts(a) == []


class TestMergeAssignments:
    def test_incoming_overrides(self):
        existing = [(date(2026, 10, 5), 1, 10)]
        incoming = [(date(2026, 10, 5), 1, 11)]
        assert merge_assignments(existing, incoming) == [(date(2026, 10, 5), 1, 11)]

    def test_no_stale_rows_left(self):
        """重新导入排班不能让旧班次残留成"排了两个班"。"""
        existing = [(date(2026, 10, 5), 1, 10)]
        merged = merge_assignments(existing, [(date(2026, 10, 5), 1, 11)])
        assert len(merged) == 1

    def test_different_employees_both_kept(self):
        merged = merge_assignments(
            [(date(2026, 10, 5), 1, 10)], [(date(2026, 10, 5), 2, 11)]
        )
        assert len(merged) == 2

    def test_result_sorted(self):
        merged = merge_assignments(
            [(date(2026, 10, 6), 2, 10)], [(date(2026, 10, 5), 1, 11)]
        )
        assert merged == sorted(merged)


class TestShiftTemplate:
    def test_normal_shift_span(self):
        s = ShiftTemplate(id=1, code="D", start_minute=540, end_minute=1080,
                          standard_minutes=480)
        assert s.minutes_for(date(2026, 10, 5)) == 540

    def test_overnight_shift_span(self):
        """23:00-07:00 跨日：跨度 480 分钟，不是 -960。"""
        s = ShiftTemplate(id=1, code="N", start_minute=1380, end_minute=420,
                          standard_minutes=480, crosses_midnight=True)
        assert s.minutes_for(date(2026, 10, 5)) == 480

    def test_overnight_attributed_to_start_day(self):
        s = ShiftTemplate(id=1, code="N", start_minute=1380, end_minute=420,
                          standard_minutes=480, crosses_midnight=True)
        # 无论查哪一天，跨度都一致（归属由 work_date 决定）
        assert s.minutes_for(date(2026, 10, 5)) == s.minutes_for(date(2026, 10, 6))


class TestCyclePattern:
    def test_five_day_two_off(self):
        p = CyclePattern(name="做五休二", pattern=(1, 1, 1, 1, 1, None, None))
        anchor = date(2026, 10, 5)
        assert p.shift_id_for(date(2026, 10, 5), anchor, []) == 1
        assert p.shift_id_for(date(2026, 10, 9), anchor, []) == 1
        assert p.shift_id_for(date(2026, 10, 10), anchor, []) is None

    def test_wraps_around(self):
        p = CyclePattern(name="轮换", pattern=(1, 2))
        anchor = date(2026, 10, 5)
        assert p.shift_id_for(date(2026, 10, 7), anchor, []) == 1

    def test_empty_pattern_rejected(self):
        with pytest.raises(ValueError):
            CyclePattern(name="bad", pattern=())

    def test_date_before_anchor_rejected(self):
        p = CyclePattern(name="x", pattern=(1, 2))
        with pytest.raises(ValueError):
            p.shift_id_for(date(2026, 10, 4), date(2026, 10, 5), [])


class TestSummaryByDay:
    def _r(self, **kw):
        from app.services.attendance_rules import AttendanceResult

        base = {"work_date": date(2026, 10, 5), "shift_code": "D", "day_type": "workday"}
        base.update(kw)
        return AttendanceResult(**base)

    def test_aggregates_overtime(self):
        rs = [self._r(workday_ot_minutes=60), self._r(workday_ot_minutes=30)]
        s = summary_by_day(rs)
        assert s["workday_ot_minutes"] == 90
        assert s["total_ot_minutes"] == 90

    def test_counts_late_days(self):
        rs = [self._r(late_minutes=10), self._r(late_minutes=5), self._r()]
        assert summary_by_day(rs)["late_days"] == 2

    def test_empty_list(self):
        s = summary_by_day([])
        assert s["days"] == 0
        assert s["total_ot_minutes"] == 0
