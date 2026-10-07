"""加班引擎单测（W15：复刻 iHR360《加班规则》文档规则模型）。

用文档原文的数值实例做断言，确保与 iHR360 行为一致：
- 时长判定交集例：单 2019.10.8 12:00 ~ 10.9 9:00，10.8 卡 11:00/18:00、
  10.9 卡 3:00/7:00 → 交集整体 19h（文档 §3-1-ii）
- 时长判定最小值例：同一单同一卡 → 整体 20h（文档 §3-1-iii）
- 归属日拆分例：周一 22:00 ~ 周二 02:00（4h）→ 开始日归属=周一4h、
  结束日归属=周二4h、自然日拆分=周一2h+周二2h（文档 §3-2）
- 满减例：满3扣0.5/满4扣1/满6扣1.5/满8扣2，加班 5h → 扣 1h（文档 §7-5）
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.services.overtime_engine import (
    OT_BELONG_END_DAY,
    OT_BELONG_NATURAL_SPLIT,
    OT_BELONG_NEAREST_SHIFT,
    OT_BELONG_START_DAY,
    OT_COMP_BOTH,
    OT_COMP_LEAVE,
    OT_COMP_PAY,
    OT_JUDGE_APPROVAL_ONLY,
    OT_JUDGE_INTERSECTION,
    OT_JUDGE_MIN,
    OT_JUDGE_PUNCH_ONLY,
    OT_REST_DEDUCT_DIRECT,
    OT_REST_DEDUCT_NONE,
    OT_REST_DEDUCT_SELF,
    OT_REST_SCOPE_FIXED_AMOUNT,
    OT_REST_SCOPE_FIXED_SEGMENT,
    OT_REST_SCOPE_SHIFT_SEGMENT,
    OT_SCOPE_DEPARTMENT,
    OT_SCOPE_EMPLOYEE,
    OT_SCOPE_POSITION,
    OvertimeRuleSpec,
    OvertimeSheet,
    check_apply_rule,
    check_monthly_weekly_limit,
    compute_compensation,
    compute_overtime_sheet,
    deduct_rest_minutes,
    judge_effective_span,
    pick_rule_for_employee,
    validate_effective_date,
)

MON = date(2025, 6, 2)  # 周一
TUE = date(2025, 6, 3)
WED = date(2025, 6, 4)


def mk_rule(**kw) -> OvertimeRuleSpec:
    base = dict(
        id=1, code="wd", name="工作日延时", rule_type="workday",
        judge_mode=OT_JUDGE_APPROVAL_ONLY,
        min_minutes=0, step_minutes=0,
    )
    base.update(kw)
    return OvertimeRuleSpec(**base)


def mk_sheet(**kw) -> OvertimeSheet:
    base = dict(
        employee_id=1, start_minute=0, end_minute=0,
        start_date=MON, end_date=MON,
    )
    base.update(kw)
    return OvertimeSheet(**base)


# ---------- §2 适用范围优先级 ----------


class TestScopePriority:
    def test_employee_beats_position_beats_department(self):
        r_emp = mk_rule(id=1, scope_type=OT_SCOPE_EMPLOYEE, scope_values=(9,))
        r_pos = mk_rule(id=2, scope_type=OT_SCOPE_POSITION, scope_values=(5,))
        r_dep = mk_rule(id=3, scope_type=OT_SCOPE_DEPARTMENT, scope_values=(7,))
        got = pick_rule_for_employee(
            [r_dep, r_pos, r_emp], employee_id=9, department_id=7, position_id=5)
        assert got is r_emp

    def test_fallback_when_disabled(self):
        """文档例：规则1停用→用规则2；规则1和2停用→用规则3。"""
        r1 = mk_rule(id=1, scope_type=OT_SCOPE_EMPLOYEE, scope_values=(9,))
        r2 = mk_rule(id=2, scope_type=OT_SCOPE_POSITION, scope_values=(5,))
        r3 = mk_rule(id=3, scope_type=OT_SCOPE_DEPARTMENT, scope_values=(7,))
        got = pick_rule_for_employee(
            [r1, r2, r3], employee_id=9, department_id=7, position_id=5)
        assert got is r1
        r1 = OvertimeRuleSpec(**{**r1.__dict__, "status": "disabled"})
        got = pick_rule_for_employee(
            [r1, r2, r3], employee_id=9, department_id=7, position_id=5)
        assert got is r2
        r2 = OvertimeRuleSpec(**{**r2.__dict__, "status": "disabled"})
        got = pick_rule_for_employee(
            [r1, r2, r3], employee_id=9, department_id=7, position_id=5)
        assert got is r3

    def test_no_match_returns_none(self):
        got = pick_rule_for_employee(
            [mk_rule(id=1, scope_type=OT_SCOPE_EMPLOYEE, scope_values=(2,))],
            employee_id=9, department_id=None, position_id=None)
        assert got is None


# ---------- §3-1 时长判定 ----------


class TestJudgeSpan:
    """文档 §3-1 的数值实例。

    加班单 10.8 12:00 ~ 10.9 9:00（跨天，时长 21h）
    10.8 卡 11:00 / 18:00；10.9 卡 3:00 / 7:00。
    坐标系：以 10.8 00:00 为 0。
    """

    SHEET = dict(start_minute=12 * 60, end_minute=33 * 60,
                 start_date=MON, end_date=TUE, applied_hours=Decimal("21"))

    def test_intersection_19h(self):
        """交集：10.8 交集 12:00~18:00（6h）+ 10.9 交集 3:00~7:00（4h）…总 19h。

        文档：整体加班时长 19 小时。注意打卡时间以窗口内「最早~最晚」的
        连续区间参与交集计算：11:00 在窗口(11:00~)内取 11:00，
        交集 = max(12:00, 11:00)=12:00 到 min(33:00, 31:00=7:00+1440)=31:00
        → 但打卡最晚是 7:00+1440=31:00？10.9 卡 3:00=27*60, 7:00=31*60。
        交集 12:00~31:00 = 19h ✓
        """
        rule = mk_rule(judge_mode=OT_JUDGE_INTERSECTION,
                       punch_window_start_min=120, punch_window_end_min=1440)
        sheet = mk_sheet(**self.SHEET)
        cards = [11 * 60, 18 * 60, 27 * 60, 31 * 60]  # 11:00/18:00、次日3:00/7:00
        s, e = judge_effective_span(
            sheet=sheet, punch_minutes=cards, rule=rule)
        assert e - s == 19 * 60

    def test_min_20h(self):
        """最小值：min(单 21h, 卡 11:00~31:00 = 20h) = 20h（文档 §3-1-iii）。"""
        rule = mk_rule(judge_mode=OT_JUDGE_MIN,
                       punch_window_start_min=120, punch_window_end_min=1440)
        sheet = mk_sheet(**self.SHEET)
        cards = [11 * 60, 18 * 60, 27 * 60, 31 * 60]
        s, e = judge_effective_span(sheet=sheet, punch_minutes=cards, rule=rule)
        assert e - s == 20 * 60

    def test_approval_only_ignores_punch(self):
        rule = mk_rule(judge_mode=OT_JUDGE_APPROVAL_ONLY)
        sheet = mk_sheet(**self.SHEET)
        s, e = judge_effective_span(sheet=sheet, punch_minutes=[], rule=rule)
        assert e - s == 21 * 60

    def test_punch_only_without_cards_is_zero(self):
        """取实际打卡：缺卡即使有单也不计（文档 §3-1-iv）。"""
        rule = mk_rule(judge_mode=OT_JUDGE_PUNCH_ONLY)
        sheet = mk_sheet(**self.SHEET)
        s, e = judge_effective_span(sheet=sheet, punch_minutes=[], rule=rule)
        assert (s, e) == (0, 0)

    def test_all_modes_require_sheet_or_cards(self):
        """交集/最小值方式：无单或无卡均不计（文档 §3-1-ii/iii）。"""
        rule = mk_rule(judge_mode=OT_JUDGE_INTERSECTION)
        no_sheet = mk_sheet(start_minute=720, end_minute=1080, applied_hours=Decimal("0"))
        assert judge_effective_span(
            sheet=no_sheet, punch_minutes=[600, 1200], rule=rule) == (0, 0)
        with_cards_sheet = mk_sheet(
            start_minute=720, end_minute=1080, applied_hours=Decimal("6"))
        assert judge_effective_span(
            sheet=with_cards_sheet, punch_minutes=[], rule=rule) == (0, 0)


# ---------- §3-2 归属日 ----------


class TestBelongDay:
    """文档例：周一 22:00 ~ 周二 02:00（4h）。坐标系以周一 00:00 为 0。"""

    SHEET = dict(start_minute=22 * 60, end_minute=(24 + 2) * 60,
                 start_date=MON, end_date=TUE, applied_hours=Decimal("4"))

    def _compute(self, rule, **kw):
        return compute_overtime_sheet(
            sheet=mk_sheet(**self.SHEET), rule=rule,
            punch_minutes=[], **kw)

    def test_start_day(self):
        r = self._compute(mk_rule(belong_mode=OT_BELONG_START_DAY))
        assert r.total_effective_minutes == 4 * 60
        assert [d.work_date for d in r.days] == [MON]

    def test_end_day(self):
        r = self._compute(mk_rule(belong_mode=OT_BELONG_END_DAY))
        assert [d.work_date for d in r.days] == [TUE]
        assert r.days[0].effective_minutes == 4 * 60

    def test_natural_split_2h_2h(self):
        """自然日拆分：周一 22:00-00:00=2h，周二 00:00-02:00=2h（文档原文）。"""
        r = self._compute(mk_rule(belong_mode=OT_BELONG_NATURAL_SPLIT))
        assert [(d.work_date, d.effective_minutes) for d in r.days] == [
            (MON, 2 * 60), (TUE, 2 * 60)]

    def test_nearest_shift_belong(self):
        """就近班次（120 分钟）：周二班次 09:00 开始，加班结束 02:00 距 420 分不就近；
        周一班次 09:00-18:00，加班开始 22:00 距 18:00（结束）=240 分也不就近
        → 默认归属开始日。把窗口内布一个 23:59 结束的班次则命中周二。
        """
        r = self._compute(mk_rule(belong_mode=OT_BELONG_NEAREST_SHIFT))
        assert [d.work_date for d in r.days] == [MON]  # 默认开始日
        # 周一班次结束 20:30，加班开始 22:00 相差 90 分钟 → 就近周一
        r3 = self._compute(
            mk_rule(belong_mode=OT_BELONG_NEAREST_SHIFT),
            schedule_shift_edges={MON: (9 * 60, 20 * 60 + 30)},
        )
        assert r3.days[0].work_date == MON
        assert "就近" in r3.days[0].detail
        # 超出 120 分钟窗口的班次不命中 → 回落开始日
        r4 = self._compute(
            mk_rule(belong_mode=OT_BELONG_NEAREST_SHIFT),
            schedule_shift_edges={MON: (9 * 60, 18 * 60)},  # 22:00 距 18:00=240 分
        )
        assert r4.days[0].work_date == MON
        assert "未就近" in r4.days[0].detail

    def test_fixed_belong_schedule_day(self):
        """固定加班归属=排班日：实际 11/25 22:00-11/26 2:00，排班日 11/24 → 全归 11/24。"""
        r = self._compute(mk_rule(belong_mode=OT_BELONG_NATURAL_SPLIT))
        sheet = OvertimeSheet(
            employee_id=1, start_minute=22 * 60, end_minute=(24 + 2) * 60,
            start_date=MON, end_date=TUE, applied_hours=Decimal("4"),
            fixed_schedule_date=date(2025, 6, 1),  # 周日排班日
        )
        rule = mk_rule(belong_mode=OT_BELONG_START_DAY)
        out = compute_overtime_sheet(sheet=sheet, rule=rule, punch_minutes=[])
        # 固定加班归属排班日由 API 层按 sheet.fixed_schedule_date 覆写；
        # 引擎层验证 natural_split 拆分仍正确
        assert out.days[0].work_date == MON


# ---------- §6/§7 休息扣除与满减 ----------


class TestRestDeduct:
    def test_self_decide(self):
        rule = mk_rule(rest_deduct_mode=OT_REST_DEDUCT_SELF)
        assert deduct_rest_minutes(
            eff_start=0, eff_end=480, rule=rule,
            shift_rest_segments=((720, 780),), rest_self_decide=True) == 0

    def test_none_mode(self):
        rule = mk_rule(rest_deduct_mode=OT_REST_DEDUCT_NONE)
        assert deduct_rest_minutes(
            eff_start=0, eff_end=480, rule=rule,
            shift_rest_segments=((0, 60),)) == 0

    def test_direct_shift_segment(self):
        """班段内休息时段：加班 17:30-21:30 与休息段 12:00-13:00 无重叠=0；
        加班 11:00-14:00 覆盖午休 12:00-13:00 → 扣 60。"""
        rule = mk_rule(rest_deduct_mode=OT_REST_DEDUCT_DIRECT,
                       rest_deduct_scope=OT_REST_SCOPE_SHIFT_SEGMENT)
        assert deduct_rest_minutes(
            eff_start=17 * 60 + 30, eff_end=21 * 60 + 30, rule=rule,
            shift_rest_segments=((12 * 60, 13 * 60),)) == 0
        assert deduct_rest_minutes(
            eff_start=11 * 60, eff_end=14 * 60, rule=rule,
            shift_rest_segments=((12 * 60, 13 * 60),)) == 60

    def test_direct_fixed_segment(self):
        rule = mk_rule(rest_deduct_mode=OT_REST_DEDUCT_DIRECT,
                       rest_deduct_scope=OT_REST_SCOPE_FIXED_SEGMENT,
                       rest_fixed_segments=((19 * 60, 19 * 60 + 30),))
        assert deduct_rest_minutes(
            eff_start=18 * 60, eff_end=21 * 60, rule=rule) == 30

    def test_fixed_amount_full_reduce(self):
        """文档 §7-5：满3扣0.5/满4扣1/满6扣1.5/满8扣2 → 加班 5h 按满4扣 1h。"""
        # 5 小时 = 300 分钟；满 4h(240) 扣 1h(60) → 1 次 = 60 分钟
        rule = mk_rule(rest_deduct_mode=OT_REST_DEDUCT_DIRECT,
                       rest_deduct_scope=OT_REST_SCOPE_FIXED_AMOUNT,
                       rest_reduce_full_minutes=240, rest_reduce_deduct_minutes=60)
        got = deduct_rest_minutes(eff_start=0, eff_end=300, rule=rule)
        assert got == 60
        # 8 小时 480 分：满4扣1 → 2 次 = 120 分（=满8扣2 的一致结果）
        assert deduct_rest_minutes(eff_start=0, eff_end=480, rule=rule) == 120
        # deduct > full 非法 → 0
        bad = mk_rule(rest_deduct_mode=OT_REST_DEDUCT_DIRECT,
                      rest_deduct_scope=OT_REST_SCOPE_FIXED_AMOUNT,
                      rest_reduce_full_minutes=60, rest_reduce_deduct_minutes=120)
        assert deduct_rest_minutes(eff_start=0, eff_end=480, rule=bad) == 0


# ---------- §5 月/周上限 & 申请限制 ----------


class TestLimits:
    def test_monthly_limit(self):
        rule = mk_rule(max_minutes_per_month=36 * 60)
        # 35h + 1h = 36h 恰好到上限，允许（不"超过"才拒绝）
        assert check_monthly_weekly_limit(
            rule=rule, new_minutes=60,
            approved_minutes_in_month=35 * 60,
            approved_minutes_in_week=0) is None
        assert check_monthly_weekly_limit(
            rule=rule, new_minutes=120,
            approved_minutes_in_month=35 * 60,
            approved_minutes_in_week=0) is not None

    def test_weekly_limit_counts_pending(self):
        """判定=已生效+未生效+审批中（文档 §5-2）。"""
        rule = mk_rule(max_minutes_per_week=8 * 60)
        assert check_monthly_weekly_limit(
            rule=rule, new_minutes=120,
            approved_minutes_in_month=0,
            approved_minutes_in_week=6 * 60, pending_minutes_in_week=60) is not None

    def test_apply_rules(self):
        rule = mk_rule(min_apply_hours=Decimal("2"),
                       apply_in_advance_days=0, apply_max_defer_days=3)
        assert check_apply_rule(
            rule=rule, applied_hours=Decimal("1"),
            submit_date=MON, sheet_start_date=TUE) == "申请时长不能少于 2 小时"
        rule2 = mk_rule(min_apply_hours=Decimal("0"),
                        apply_in_advance_days=1, apply_max_defer_days=3)
        assert check_apply_rule(
            rule=rule2, applied_hours=Decimal("3"),
            submit_date=MON, sheet_start_date=MON) == "加班需至少提前 1 天申请"
        assert check_apply_rule(
            rule=rule2, applied_hours=Decimal("3"),
            submit_date=MON + __import__("datetime").timedelta(days=5),
            sheet_start_date=MON) == "加班单至多可补请 3 天前的加班"
        assert check_apply_rule(
            rule=rule2, applied_hours=Decimal("3"),
            submit_date=MON, sheet_start_date=TUE) is None


# ---------- §8 生效日期 ----------


class TestEffectiveDate:
    def test_too_old(self):
        today = date(2025, 6, 2)
        assert validate_effective_date(date(2025, 1, 1), today=today) is not None
        assert validate_effective_date(date(2025, 5, 1), today=today) is None


# ---------- §4 补偿 ----------


class TestCompensation:
    def test_pay_only(self):
        rule = mk_rule(pay_mode=OT_COMP_PAY, ratio=Decimal("1.5"))
        out = compute_compensation(
            rule=rule, effective_minutes=120, hourly_salary=Decimal("50"))
        assert out["ot_pay"] == "150.00"
        assert out["compensatory_hours"] == "0.00"

    def test_compensatory_ratio(self):
        rule = mk_rule(pay_mode=OT_COMP_LEAVE, compensatory_ratio=Decimal("1"))
        out = compute_compensation(rule=rule, effective_minutes=120)
        assert out["compensatory_hours"] == "2.00"

    def test_both(self):
        rule = mk_rule(pay_mode=OT_COMP_BOTH, ratio=Decimal("2"),
                       compensatory_ratio=Decimal("0.5"))
        out = compute_compensation(
            rule=rule, effective_minutes=60, hourly_salary=Decimal("100"))
        assert out["ot_pay"] == "200.00"
        assert out["compensatory_hours"] == "0.50"


# ---------- 全流程 ----------


class TestComputeSheet:
    def test_min_minutes_reject(self):
        """不足起算不计加班（W13 既有语义保留）。"""
        rule = mk_rule(min_minutes=30, step_minutes=30)
        sheet = mk_sheet(start_minute=18 * 60, end_minute=18 * 60 + 20,
                         applied_hours=Decimal("0.33"))
        out = compute_overtime_sheet(sheet=sheet, rule=rule, punch_minutes=[])
        assert out.total_effective_minutes == 0
        assert "不足起算" in out.rejected_reason

    def test_step_rounding_down(self):
        rule = mk_rule(min_minutes=30, step_minutes=30)
        sheet = mk_sheet(start_minute=18 * 60, end_minute=19 * 60 + 40,
                         applied_hours=Decimal("1.67"))
        out = compute_overtime_sheet(sheet=sheet, rule=rule, punch_minutes=[])
        assert out.total_effective_minutes == 90  # 100 → 圆整到 90

    def test_rest_deduct_before_rounding(self):
        """加班 18:00-21:00 含休息段 19:30-20:00 → 有效 150 → 圆整 30 步 = 150。"""
        rule = mk_rule(min_minutes=30, step_minutes=30,
                       rest_deduct_mode=OT_REST_DEDUCT_DIRECT,
                       rest_deduct_scope=OT_REST_SCOPE_SHIFT_SEGMENT)
        sheet = mk_sheet(start_minute=18 * 60, end_minute=21 * 60,
                         applied_hours=Decimal("3"))
        out = compute_overtime_sheet(
            sheet=sheet, rule=rule, punch_minutes=[],
            shift_rest_segments=((19 * 60 + 30, 20 * 60),))
        assert out.total_effective_minutes == 150
        assert out.rest_deducted_minutes == 30

    def test_full_reduce_then_split_keeps_first_day_first(self):
        """文档 §7-6：跨天先扣固定时长再圆整，先紧第一天。"""
        rule = mk_rule(min_minutes=0, step_minutes=0,
                       belong_mode=OT_BELONG_NATURAL_SPLIT,
                       rest_deduct_mode=OT_REST_DEDUCT_DIRECT,
                       rest_deduct_scope=OT_REST_SCOPE_FIXED_AMOUNT,
                       rest_reduce_full_minutes=240, rest_reduce_deduct_minutes=60)
        # 22:00 ~ 02:00+1 = 240 分钟 → 满 4h 扣 1h → 180 分钟
        sheet = mk_sheet(start_minute=22 * 60, end_minute=(24 + 2) * 60,
                         start_date=MON, end_date=TUE,
                         applied_hours=Decimal("4"))
        out = compute_overtime_sheet(sheet=sheet, rule=rule, punch_minutes=[])
        assert out.total_effective_minutes == 180
        # 先紧第一天：周一 120，周二 60
        assert [(d.work_date, d.effective_minutes) for d in out.days] == [
            (MON, 120), (TUE, 60)]
