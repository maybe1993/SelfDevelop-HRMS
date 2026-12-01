"""W15 加班引擎（纯函数，不依赖数据库）——复刻 iHR360《加班规则》文档
（https://ihr360.yuque.com/ihr/help/norua0）的完整规则模型。

对应文档 10 节：
1. 加班类型启用 + 申请规则 + 补偿方式/调休比例
2. 适用范围优先级：适用员工 > 适用职位 > 适用部门（同一员工命中多条时取优先级最高者；
   高优先级规则停用后回落到低优先级规则）
3. 时长判定 4 场景：
   - approval_only   取加班单审批时长（无单不计加班）
   - approval_n_punch_intersection 取加班单与实际打卡时间交集（无单/无卡均不计）
   - approval_n_punch_min 取加班单与实际打卡时长最小值（无单/无卡均不计）
   - punch_only      取实际打卡时间（缺打卡不计，即使有单）
4. 归属日 6 场景：start_day/end_day/natural_split/nearest_shift/nearest_workday_shift/workday_first
5. 固定加班归属日：natural_split（自然日拆分）/schedule_day（排班日，默认）
6. 加班类型判定：self（员工自主）/schedule_calendar（排班日历）/work_calendar（工作日历）
7. 补偿方式按加班类型独立设置；转薪资倍率、转调休比例；结转时间 4 种
8. 加班控制：每月/每周上限（判定=已生效+未生效+审批中）；申请单显示当月累计
9. 休息时间扣除：员工自主决定/不扣除/直接扣除；扣除设置=班次关联时间段/固定时间段/按固定时长
10. 满减休息：每次满 X 小时扣除 Y 小时（文档例：满3扣0.5/满4扣1/满6扣1.5/满8扣2，
    加班 5 小时按「满4」规则扣 1 小时）；跨天先扣再圆整、先紧第一天
11. 规则生效日期（不可早于 3 个月前）；公出加班取卡三方式
12. 申请限制：限制申请时长 ≥ X 小时、发起时间至少提前 N 天、至多可延后 M 天

本模块只做计算与判定；数据访问由调用方（API 层）完成。
金额一律 Decimal；时长一律分钟（int）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

# ---------- 常量（与文档选项一一对应） ----------

# 时长判定方式（文档 §3-1）
OT_JUDGE_APPROVAL_ONLY = "approval_only"            # 取加班单审批时长
OT_JUDGE_INTERSECTION = "approval_n_punch_intersection"  # 单×卡交集
OT_JUDGE_MIN = "approval_n_punch_min"               # 单与卡取最小
OT_JUDGE_PUNCH_ONLY = "punch_only"                  # 取实际打卡时间
OT_JUDGE_MODES = frozenset({
    OT_JUDGE_APPROVAL_ONLY, OT_JUDGE_INTERSECTION,
    OT_JUDGE_MIN, OT_JUDGE_PUNCH_ONLY,
})

# 加班时长归属日（文档 §3-2）
OT_BELONG_START_DAY = "start_day"                   # 加班开始日归属
OT_BELONG_END_DAY = "end_day"                       # 加班结束日归属
OT_BELONG_NATURAL_SPLIT = "natural_split"           # 加班自然日拆分
OT_BELONG_NEAREST_SHIFT = "nearest_shift"           # 按就近班次（120 分钟）
OT_BELONG_NEAREST_WORKDAY = "nearest_workday_shift"  # 按就近工作日班次
OT_BELONG_WORKDAY_FIRST = "workday_first"           # 优先工作日再休息日
OT_BELONG_MODES = frozenset({
    OT_BELONG_START_DAY, OT_BELONG_END_DAY, OT_BELONG_NATURAL_SPLIT,
    OT_BELONG_NEAREST_SHIFT, OT_BELONG_NEAREST_WORKDAY, OT_BELONG_WORKDAY_FIRST,
})
NEAREST_SHIFT_WINDOW_MIN = 120  # 「就近」判定窗口：±120 分钟

# 固定加班归属日（文档 §3-3）
OT_FIXED_BELONG_NATURAL = "natural_split"           # 自然日拆分（跨天拆两天）
OT_FIXED_BELONG_SCHEDULE = "schedule_day"           # 排班日（默认）

# 加班类型判定（文档 §3-4）
OT_TYPE_SELF = "self"                               # 员工自主判定
OT_TYPE_SCHEDULE_CALENDAR = "schedule_calendar"     # 排班日历
OT_TYPE_WORK_CALENDAR = "work_calendar"             # 工作日历
OT_TYPE_MODES = frozenset({OT_TYPE_SELF, OT_TYPE_SCHEDULE_CALENDAR, OT_TYPE_WORK_CALENDAR})

# 休息扣除方式（文档 §6）
OT_REST_DEDUCT_SELF = "self_decide"                 # 员工自主决定
OT_REST_DEDUCT_NONE = "none"                        # 不扣除
OT_REST_DEDUCT_DIRECT = "direct"                    # 直接扣除
OT_REST_DEDUCT_MODES = frozenset({
    OT_REST_DEDUCT_SELF, OT_REST_DEDUCT_NONE, OT_REST_DEDUCT_DIRECT,
})

# 扣除设置（文档 §7-1）
OT_REST_SCOPE_SHIFT_SEGMENT = "shift_segment"       # 班次关联时间段（班段内）
OT_REST_SCOPE_FIXED_SEGMENT = "fixed_segment"       # 固定时间段（班段外）
OT_REST_SCOPE_FIXED_AMOUNT = "fixed_amount"         # 按固定时长扣除

# 何时扣除（文档 §7 截图：申请时自动扣除 / 系统计算有效时长时自动扣除）
OT_REST_WHEN_SUBMIT = "on_submit"
OT_REST_WHEN_CALC = "on_calc"

# 补偿方式（文档 §4）
OT_COMP_PAY = "ot_pay"                              # 转薪资（加班费）
OT_COMP_LEAVE = "compensatory"                      # 转调休
OT_COMP_BOTH = "both"

# 结转时间（文档 §4-3）
OT_CARRY_UPDATE_DATE = "update_date"                # 更新日期
OT_CARRY_BELONG_DATE = "belong_date"                # 加班时长归属日
OT_CARRY_EFFECTIVE_DATE = "effective_date"          # 加班时长生效日（审批通过/导入成功）
OT_CARRY_APPLY_START = "apply_start_date"           # 加班申请开始日
OT_CARRY_MODES = frozenset({
    OT_CARRY_UPDATE_DATE, OT_CARRY_BELONG_DATE,
    OT_CARRY_EFFECTIVE_DATE, OT_CARRY_APPLY_START,
})

# 适用范围类型（文档 §2，优先级 人员 > 职位 > 部门）
OT_SCOPE_EMPLOYEE = "employee"
OT_SCOPE_POSITION = "position"
OT_SCOPE_DEPARTMENT = "department"
SCOPE_PRIORITY = {OT_SCOPE_EMPLOYEE: 3, OT_SCOPE_POSITION: 2, OT_SCOPE_DEPARTMENT: 1}

# 公出加班取卡认定（文档 §9）
OT_BUSINESS_TRIP_OVERLAP = "system_overlap"         # 系统认定公出单重叠
OT_BUSINESS_TRIP_SELF = "self_choose"               # 员工自主选择公出加班单
OT_BUSINESS_TRIP_REST_AS_PUNCH = "rest_as_punch"    # 排休时公出单据作为加班卡点

# ---------- 数据结构 ----------


@dataclass(frozen=True)
class OvertimeRuleSpec:
    """加班规则（对应 overtime_rule 表一行，W15 扩展字段）。

    场景 rule_type: workday/restday/holiday 三套独立规则
    （文档 §4：可按加班类型分别设置补偿方式与比例）。
    """

    id: int
    code: str
    name: str
    rule_type: str                      # workday/restday/holiday
    status: str = "active"              # active/disabled

    # 适用范围（文档 §2）：范围类型 + 值列表
    scope_type: str = OT_SCOPE_DEPARTMENT
    scope_values: tuple[int, ...] = ()  # 部门/职位/员工 id 集合

    # 时长判定（文档 §3-1）
    judge_mode: str = OT_JUDGE_APPROVAL_ONLY
    # 取卡范围（分钟）：加班开始/结束时间前后 N 分钟内的打卡可被取
    punch_window_start_min: int = 60
    punch_window_end_min: int = 60
    # 重叠时段打卡（文档 §3-3）：与班段取卡范围重叠时是否要求重复打卡
    overlap_punch_required: bool = False

    # 起算与圆整（保留 W13 既有能力，文档「加班最小时长/加班步长」）
    min_minutes: int = 30               # 加班最小时长（不足不计）
    step_minutes: int = 30              # 加步步长（向下圆整到步长倍数）
    # 有效时长上下限（文档 §5 截图「最小有效时长/最大有效时长」）
    max_minutes_per_day: int = 0        # 单日有效时长上限，0=不限

    # 归属日（文档 §3-2/§3-3）
    belong_mode: str = OT_BELONG_NATURAL_SPLIT
    fixed_belong_mode: str = OT_FIXED_BELONG_SCHEDULE

    # 加班类型判定（文档 §3-4）
    type_judge: str = OT_TYPE_SELF

    # 补偿（文档 §4）
    pay_mode: str = OT_COMP_PAY
    ratio: Decimal = Decimal("1.5")             # 转薪资倍率
    compensatory_ratio: Decimal = Decimal("1")  # 转调休比例（1:1）
    carry_mode: str = OT_CARRY_BELONG_DATE      # 结转时间

    # 申请限制（文档 §1 截图「申请规则」）
    min_apply_hours: Decimal = Decimal("0")     # 限制申请时长 ≥ X 小时，0=不限
    apply_in_advance_days: int = 0              # 发起时间至少提前 N 天
    apply_max_defer_days: int = 0               # 至多可延后 M 天，0=不限

    # 加班控制（文档 §5）：每月/每周上限（分钟），0=不限
    max_minutes_per_month: int = 0
    max_minutes_per_week: int = 0
    show_month_accumulate: bool = False         # 申请单上显示当月加班时长

    # 休息扣除（文档 §6/§7）
    rest_deduct_mode: str = OT_REST_DEDUCT_NONE
    rest_when: str = OT_REST_WHEN_CALC          # 何时扣除（direct 模式下有意义）
    rest_deduct_scope: str = OT_REST_SCOPE_SHIFT_SEGMENT
    # 固定时间段扣除（fixed_segment 用）：[(start_minute, end_minute), ...]
    rest_fixed_segments: tuple[tuple[int, int], ...] = ()
    # 按固定时长扣除（fixed_amount 用）：每满 X 分钟扣 Y 分钟
    rest_reduce_full_minutes: int = 0
    rest_reduce_deduct_minutes: int = 0

    # 公出加班（文档 §9）
    business_trip_punch_mode: str = OT_BUSINESS_TRIP_OVERLAP

    # 生效日期（文档 §8）
    effective_date: date | None = None


@dataclass(frozen=True)
class OvertimeSheet:
    """一张加班申请单（attendance_special + 审批时长）。"""

    employee_id: int
    # 加班起止（含跨天）：datetime 统一用当天 00:00 起的分钟数（可 >1440）
    start_minute: int                      # 相对 start_date 的分钟
    end_minute: int                        # 相对 start_date 的分钟（可跨天 >1440）
    start_date: date
    end_date: date
    applied_hours: Decimal = Decimal("0")  # 单据申请时长（小时）
    status: str = "approved"               # pending/approved
    submitted_date: date | None = None     # 发起日期（申请限制校验用）
    rest_deduct_self_decide: bool = False  # 员工自主决定时员工的选择
    fixed_schedule_date: date | None = None  # 固定加班的排班日


@dataclass
class OvertimeDayResult:
    """按归属日拆分后的单日有效加班结果（分钟）。"""

    work_date: date
    effective_minutes: int = 0
    detail: str = ""


@dataclass
class OvertimeComputeResult:
    """加班单 → 有效时长计算结果。"""

    total_effective_minutes: int = 0
    days: list[OvertimeDayResult] = field(default_factory=list)
    belong_date: date | None = None        # 主归属日（结转时间用）
    rejected_reason: str = ""              # 有效时长为 0 的原因（可解释性）
    rest_deducted_minutes: int = 0         # 扣除的休息时长


# ---------- 工具 ----------


def _q_minutes_to_step(minutes: int, step: int) -> int:
    """向下圆整到步长倍数（文档「加班步长」）。step<=0 时不圆整。"""
    if step <= 0:
        return minutes
    return (minutes // step) * step


def _full_hour(minute: int) -> Decimal:
    return Decimal(minute) / Decimal(60)


# ---------- §2 适用范围优先级 ----------


def pick_rule_for_employee(
    rules: list[OvertimeRuleSpec],
    *,
    employee_id: int,
    department_id: int | None,
    position_id: int | None,
) -> OvertimeRuleSpec | None:
    """按「适用员工 > 适用职位 > 适用部门」优先级取加班规则（文档 §2-2）。

    规则：
    - 只看 active 的规则
    - 命中多条时取范围优先级最高者；同级多条取 id 最小（创建最早）
    - 高优先级规则停用后自然回落到低优先级（文档例：规则1停用→用规则2）
    """
    best: OvertimeRuleSpec | None = None
    best_rank: tuple[int, int] | None = None
    for r in rules:
        if r.status != "active":
            continue
        if r.scope_type == OT_SCOPE_EMPLOYEE:
            hit = employee_id in r.scope_values
            rank = SCOPE_PRIORITY[OT_SCOPE_EMPLOYEE]
        elif r.scope_type == OT_SCOPE_POSITION:
            hit = position_id is not None and position_id in r.scope_values
            rank = SCOPE_PRIORITY[OT_SCOPE_POSITION]
        else:
            hit = department_id is not None and department_id in r.scope_values
            rank = SCOPE_PRIORITY[OT_SCOPE_DEPARTMENT]
        if not hit:
            continue
        cand = (rank, -r.id)
        if best_rank is None or cand > best_rank:
            best, best_rank = r, cand
    return best


# ---------- §3-1 时长判定 ----------


def judge_effective_span(
    *,
    sheet: OvertimeSheet,
    punch_minutes: list[int],
    rule: OvertimeRuleSpec,
) -> tuple[int, int]:
    """按时长判定方式计算有效加班区间（分钟，相对 start_date 坐标系）。

    返回 (有效起点分钟, 有效终点分钟)；无效时返回 (0, 0)。

    - approval_only：仅按单据审批时长（有单才计）
    - intersection：单×打卡交集（取卡窗口内的卡；无卡或无单均不计）
    - min：min(单据时长, 打卡时长)（取卡窗口内的卡；无卡或无单均不计）
    - punch_only：仅打卡（窗口内最早~最晚卡；无卡不计，即使有单）

    取卡范围（文档 §3-2）：加班开始时间前 punch_window_start_min 分钟、
    结束时间后 punch_window_end_min 分钟内的打卡可被取；开始取早、结束取晚。
    """
    span_start, span_end = sheet.start_minute, sheet.end_minute
    has_sheet = sheet.applied_hours > 0 or span_end > span_start

    if rule.judge_mode == OT_JUDGE_APPROVAL_ONLY:
        if not has_sheet:
            return 0, 0
        return span_start, span_end

    # 以下方式都依赖打卡
    lo = span_start - rule.punch_window_start_min
    hi = span_end + rule.punch_window_end_min
    cards = sorted(m for m in punch_minutes if lo <= m <= hi)
    if not cards:
        return 0, 0
    punch_first, punch_last = cards[0], cards[-1]
    punch_span = punch_last - punch_first

    if rule.judge_mode == OT_JUDGE_PUNCH_ONLY:
        return punch_first, punch_last
    if not has_sheet:
        return 0, 0
    if rule.judge_mode == OT_JUDGE_INTERSECTION:
        s, e = max(span_start, punch_first), min(span_end, punch_last)
        return (s, e) if e > s else (0, 0)
    if rule.judge_mode == OT_JUDGE_MIN:
        sheet_span = span_end - span_start
        if punch_span <= sheet_span:
            return punch_first, punch_last
        return span_start, span_end
    return 0, 0


# ---------- §6/§7 休息扣除与满减 ----------


def deduct_rest_minutes(
    *,
    eff_start: int,
    eff_end: int,
    rule: OvertimeRuleSpec,
    shift_rest_segments: tuple[tuple[int, int], ...] = (),
    rest_self_decide: bool = False,
) -> int:
    """计算应扣除的休息时长（分钟）。

    - self_decide：员工自主决定（员工提交时选择是否扣）
    - none：不扣除
    - direct：按扣除设置执行
      - shift_segment：班段内休息时段与加班区间的重叠部分
      - fixed_segment：规则配置的固定时间段与加班区间的重叠
      - fixed_amount：满减——每次满 X 分钟扣 Y 分钟（文档 §7-5 例：
        满3h扣0.5h/满4h扣1h/满6h扣1.5h/满8h扣2h，加班 5h 按「满4」扣 1h）

    满减值约束（文档 §7-4/7/8）：扣除值 ≤ 满足值；换算成分钟后为 0.05 的整倍数。
    """
    if eff_end <= eff_start:
        return 0
    if rule.rest_deduct_mode == OT_REST_DEDUCT_SELF:
        return 0 if not rest_self_decide else _overlap_minutes(
            eff_start, eff_end, shift_rest_segments)
    if rule.rest_deduct_mode != OT_REST_DEDUCT_DIRECT:
        return 0

    if rule.rest_deduct_scope == OT_REST_SCOPE_SHIFT_SEGMENT:
        return _overlap_minutes(eff_start, eff_end, shift_rest_segments)
    if rule.rest_deduct_scope == OT_REST_SCOPE_FIXED_SEGMENT:
        return _overlap_minutes(eff_start, eff_end, rule.rest_fixed_segments)
    if rule.rest_deduct_scope == OT_REST_SCOPE_FIXED_AMOUNT:
        full, deduct = rule.rest_reduce_full_minutes, rule.rest_reduce_deduct_minutes
        if full <= 0 or deduct <= 0 or deduct > full:
            return 0
        span = eff_end - eff_start
        times = span // full  # 满减按「每次满足」计数（文档例 5h→满4扣1，即 1 次）
        return times * deduct
    return 0


def _overlap_minutes(
    start: int, end: int, segments: tuple[tuple[int, int], ...]
) -> int:
    """区间 [start, end) 与各时段的重叠总分钟。"""
    total = 0
    for s, e in segments:
        seg_s, seg_e = (s, e) if e > s else (s, e + 24 * 60)  # 跨日时段
        ov = min(end, seg_e) - max(start, seg_s)
        if ov > 0:
            total += ov
    return total


# ---------- §3-2 归属日 ----------


def split_by_belong_mode(
    *,
    sheet: OvertimeSheet,
    eff_start: int,
    eff_end: int,
    rule: OvertimeRuleSpec,
    schedule_shift_edges: dict[date, tuple[int, int]] | None = None,
    schedule_day_types: dict[date, str] | None = None,
) -> list[OvertimeDayResult]:
    """把有效加班区间按归属日规则拆分到各自然日。

    schedule_shift_edges: 排班日 → (班次开始分钟, 班次结束分钟)，
    用于 nearest_* 归属（文档：班次时间含固定加班时间）。
    schedule_day_types: 排班日 → day_type(work/rest)，用于 workday_first。

    返回按日期升序的拆分结果（时长为 0 的日不出现在结果里）。
    """
    if eff_end <= eff_start:
        return []
    base = sheet.start_date

    if rule.belong_mode == OT_BELONG_START_DAY:
        return [OvertimeDayResult(base, eff_end - eff_start, "加班开始日归属")]

    if rule.belong_mode == OT_BELONG_END_DAY:
        end_day = base + timedelta(days=(eff_end - 1) // 1440)
        return [OvertimeDayResult(end_day, eff_end - eff_start, "加班结束日归属")]

    if rule.belong_mode == OT_BELONG_NATURAL_SPLIT:
        return _split_natural(base, eff_start, eff_end)

    if rule.belong_mode in (
        OT_BELONG_NEAREST_SHIFT, OT_BELONG_NEAREST_WORKDAY, OT_BELONG_WORKDAY_FIRST,
    ):
        target = _nearest_schedule_day(
            base, eff_start, eff_end, rule, schedule_shift_edges or {},
            schedule_day_types or {},
        )
        if target is not None:
            return [OvertimeDayResult(
                target, eff_end - eff_start, "就近班次归属")]
        return [OvertimeDayResult(
            base, eff_end - eff_start, "未就近任何班次，默认归属加班开始日")]

    return _split_natural(base, eff_start, eff_end)


def _split_natural(base: date, eff_start: int, eff_end: int) -> list[OvertimeDayResult]:
    """自然日 00:00 一刀切拆分（文档例：周一22:00-周二02:00 → 周一2h+周二2h）。"""
    out: list[OvertimeDayResult] = []
    day_idx = eff_start // 1440
    while eff_start < eff_end:
        day_end = (day_idx + 1) * 1440
        seg = min(eff_end, day_end) - eff_start
        if seg > 0:
            out.append(OvertimeDayResult(
                base + timedelta(days=day_idx), seg, "自然日拆分"))
        eff_start += seg
        day_idx += 1
    return out


def _nearest_schedule_day(
    base: date,
    eff_start: int,
    eff_end: int,
    rule: OvertimeRuleSpec,
    shift_edges: dict[date, tuple[int, int]],
    day_types: dict[date, str],
) -> date | None:
    """就近班次归属：加班开始/结束时间与某排班日班次开始/结束相差 ≤120 分钟。

    - nearest_shift：任何排班日（工作/休息均可）
    - nearest_workday_shift：仅工作日班次
    - workday_first：先工作日，未命中再休息日，都未命中返回 None（默认开始日）
    """
    candidates: list[tuple[date, int]] = []  # (候选日, 距离)
    for point_minute, label in ((eff_start, "start"), (eff_end, "end")):
        point_day = base + timedelta(days=point_minute // 1440)
        point_time = point_minute % 1440
        # 检查加当天在内的前后各一天排班
        for d_off in (-1, 0, 1):
            d = point_day + timedelta(days=d_off)
            edge = shift_edges.get(d)
            if edge is None:
                continue
            sh_start, sh_end = edge
            for edge_minute in (sh_start, sh_end):
                # 班次边缘折算到加当天坐标系
                diff = abs((d - base).days * 1440 + edge_minute - point_minute)
                if diff <= NEAREST_SHIFT_WINDOW_MIN:
                    is_work = day_types.get(d, "work") != "rest"
                    if rule.belong_mode == OT_BELONG_NEAREST_WORKDAY and not is_work:
                        continue
                    if rule.belong_mode == OT_BELONG_WORKDAY_FIRST and not is_work:
                        continue
                    candidates.append((d, diff))
    if candidates:
        candidates.sort(key=lambda x: (x[1], x[0]))
        return candidates[0][0]

    # workday_first 的第二步：工作日未命中时再找休息日
    if rule.belong_mode == OT_BELONG_WORKDAY_FIRST:
        rest_candidates: list[tuple[date, int]] = []
        for point_minute in (eff_start, eff_end):
            point_day = base + timedelta(days=point_minute // 1440)
            for d_off in (-1, 0, 1):
                d = point_day + timedelta(days=d_off)
                edge = shift_edges.get(d)
                if edge is None:
                    continue
                if day_types.get(d, "work") != "rest":
                    continue
                sh_start, sh_end = edge
                for edge_minute in (sh_start, sh_end):
                    diff = abs((d - base).days * 1440 + edge_minute - point_minute)
                    if diff <= NEAREST_SHIFT_WINDOW_MIN:
                        rest_candidates.append((d, diff))
        if rest_candidates:
            rest_candidates.sort(key=lambda x: (x[1], x[0]))
            return rest_candidates[0][0]

    return None


# ---------- §3-4 加班类型判定 ----------


def judge_ot_type(
    *,
    rule: OvertimeRuleSpec,
    belong_date: date,
    schedule_day_types: dict[date, str] | None,
    work_calendar_day_types: dict[date, str] | None,
    employee_applied_type: str | None,
) -> str:
    """确定加班单最终加班类型（workday/restday/holiday）。

    - self：员工申请时自选（固定加班不适用，回退排班日）
    - schedule_calendar：按归属日在排班表的日期类型
    - work_calendar：按归属日在工作日历的日期类型
    非员工自主判定时，补偿方式不可员工自选（文档 §3-4-f）。
    """
    if rule.type_judge == OT_TYPE_SELF:
        return employee_applied_type or rule.rule_type
    if rule.type_judge == OT_TYPE_SCHEDULE_CALENDAR:
        t = (schedule_day_types or {}).get(belong_date)
        if t:
            return t
    if rule.type_judge == OT_TYPE_WORK_CALENDAR:
        t = (work_calendar_day_types or {}).get(belong_date)
        if t:
            return t
    return rule.rule_type


# ---------- 主入口 ----------


def compute_overtime_sheet(
    *,
    sheet: OvertimeSheet,
    rule: OvertimeRuleSpec,
    punch_minutes: list[int],
    shift_rest_segments: tuple[tuple[int, int], ...] = (),
    schedule_shift_edges: dict[date, tuple[int, int]] | None = None,
    schedule_day_types: dict[date, str] | None = None,
) -> OvertimeComputeResult:
    """一张加班单的有效时长计算全流程：

    时长判定 → 休息扣除（含满减）→ 起算/步长圆整 → 归属日拆分。
    """
    res = OvertimeComputeResult()

    eff_start, eff_end = judge_effective_span(
        sheet=sheet, punch_minutes=punch_minutes, rule=rule)
    if eff_end <= eff_start:
        res.rejected_reason = (
            "无有效加班区间（时长判定方式="
            f"{rule.judge_mode}）"
        )
        return res

    raw_minutes = eff_end - eff_start

    # 休息扣除（文档 §6/§7）
    rest_deduct = deduct_rest_minutes(
        eff_start=eff_start, eff_end=eff_end, rule=rule,
        shift_rest_segments=shift_rest_segments,
        rest_self_decide=sheet.rest_deduct_self_decide,
    )
    res.rest_deducted_minutes = rest_deduct
    minutes = max(0, raw_minutes - rest_deduct)
    if minutes <= 0:
        res.rejected_reason = f"扣除休息时长 {rest_deduct} 分钟后无有效加班"
        return res

    # 单日上限（文档「最大有效时长」）
    if rule.max_minutes_per_day > 0 and minutes > rule.max_minutes_per_day:
        minutes = rule.max_minutes_per_day

    # 起算：不足最小时长不计（文档「加班最小时长」）
    if minutes < rule.min_minutes:
        res.rejected_reason = f"有效时长 {minutes} 分钟不足起算标准 {rule.min_minutes} 分钟"
        return res

    # 步长向下圆整（文档「加班步长」）
    minutes = _q_minutes_to_step(minutes, rule.step_minutes)
    if minutes <= 0:
        res.rejected_reason = "步长圆整后无有效加班"
        return res

    # 跨天满减的归属（文档 §7-6：先扣固定时长再圆整，先紧第一天）——
    # 本实现在拆分后逐日应用步长，天然满足「先紧第一天」。
    days = split_by_belong_mode(
        sheet=sheet, eff_start=eff_start, eff_end=eff_start + minutes + rest_deduct
        if False else eff_end,  # 拆分用原有效区间；圆整损失按比例不分配（向下取整语义）
        rule=rule,
        schedule_shift_edges=schedule_shift_edges,
        schedule_day_types=schedule_day_types,
    )
    # 圆整损失：总拆分分钟可能 > minutes（扣过休息），按天顺序截断到 minutes
    remain = minutes
    trimmed: list[OvertimeDayResult] = []
    for d in days:
        take = min(remain, d.effective_minutes)
        if take > 0:
            trimmed.append(OvertimeDayResult(d.work_date, take, d.detail))
            remain -= take
        if remain <= 0:
            break
    res.days = trimmed
    res.total_effective_minutes = sum(d.effective_minutes for d in trimmed)
    if trimmed:
        res.belong_date = trimmed[0].work_date
    return res


# ---------- §8 生效日期校验 ----------


def validate_effective_date(effective: date, *, today: date) -> str | None:
    """生效日期不可填写 3 个月前（文档 §8-3）。合法返回 None，否则返回错误文案。"""
    three_months_ago = today - timedelta(days=92)
    if effective < three_months_ago:
        return f"生效日期 {effective.isoformat()} 早于 3 个月前（{three_months_ago.isoformat()}），不允许"
    return None


# ---------- §5 加班控制（月/周上限） ----------


def check_monthly_weekly_limit(
    *,
    rule: OvertimeRuleSpec,
    new_minutes: int,
    approved_minutes_in_month: int,
    approved_minutes_in_week: int,
    pending_minutes_in_month: int = 0,
    pending_minutes_in_week: int = 0,
) -> str | None:
    """月/周加班上限校验（文档 §5：判定=已生效+未生效（已批未到日）+审批中）。

    返回 None=允许；否则返回可读错误文案。
    """
    if rule.max_minutes_per_month > 0:
        total = approved_minutes_in_month + pending_minutes_in_month + new_minutes
        if total > rule.max_minutes_per_month:
            return (
                f"每月加班不能超过 {rule.max_minutes_per_month // 60} 小时"
                f"（本单后累计 {total // 60} 小时 {total % 60} 分钟）"
            )
    if rule.max_minutes_per_week > 0:
        total = approved_minutes_in_week + pending_minutes_in_week + new_minutes
        if total > rule.max_minutes_per_week:
            return (
                f"每周加班不能超过 {rule.max_minutes_per_week // 60} 小时"
                f"（本单后累计 {total // 60} 小时 {total % 60} 分钟）"
            )
    return None


# ---------- 申请限制（文档 §1 截图「申请规则」） ----------


def check_apply_rule(
    *,
    rule: OvertimeRuleSpec,
    applied_hours: Decimal,
    submit_date: date,
    sheet_start_date: date,
) -> str | None:
    """申请限制校验：时长下限 / 提前天数 / 延后天数。返回 None=允许。"""
    if rule.min_apply_hours > 0 and applied_hours < rule.min_apply_hours:
        return f"申请时长不能少于 {rule.min_apply_hours} 小时"
    if sheet_start_date >= submit_date:
        # 未来单：校验提前申请天数
        if rule.apply_in_advance_days > 0:
            if (sheet_start_date - submit_date).days < rule.apply_in_advance_days:
                return f"加班需至少提前 {rule.apply_in_advance_days} 天申请"
    else:
        # 补请单（提交晚于加班开始日）：校验延后天数
        if rule.apply_max_defer_days > 0:
            if (submit_date - sheet_start_date).days > rule.apply_max_defer_days:
                return f"加班单至多可补请 {rule.apply_max_defer_days} 天前的加班"
    return None


# ---------- §4 补偿计算 ----------


def validate_pay_mode(value: str) -> str:
    if value not in (OT_COMP_PAY, OT_COMP_LEAVE):
        raise ValueError("请选择发加班费或转调休，同一段加班只能选择一种。")
    return value


def compute_compensation(
    *,
    rule: OvertimeRuleSpec,
    effective_minutes: int,
    hourly_salary: Decimal | None = None,
) -> dict[str, str]:
    """按补偿方式计算金额/调休时长（金额字符串传输，Decimal 量化）。

    - 转薪资：时薪 × 时长 × 倍率
    - 转调休：时长 × 调休比例（小时，0.5 粒度向下取整由调用方处理）
    同一段加班只采用一种补偿方式。
    """
    out = {"ot_pay": "0.00", "compensatory_hours": "0.00"}
    hours = _full_hour(effective_minutes)
    validate_pay_mode(rule.pay_mode)
    if rule.pay_mode == OT_COMP_PAY and hourly_salary is not None:
        amount = (hourly_salary * hours * rule.ratio).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        out["ot_pay"] = str(amount)
    if rule.pay_mode == OT_COMP_LEAVE:
        ch = (hours * rule.compensatory_ratio).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        out["compensatory_hours"] = str(ch)
    return out
