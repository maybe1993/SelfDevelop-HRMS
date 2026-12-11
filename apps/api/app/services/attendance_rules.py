"""考勤规则组与排班计算（纯逻辑，不依赖数据库）。

对应 docs/design/attendance-and-import-api.md。

核心设计取舍（响应「不要为了服务器运行质量导致系统不好用」）：
- 所有规则参数来自**规则组配置**，不硬编码在计算路径
- 工时计算用 Decimal，金额/工时不出现 float 误差
- 加班三分（工作日/休息日/法定节假日）独立统计，不合并成单一字段（INV-003）
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from datetime import date, timedelta

HOURS_PER_DAY = Decimal(8)
ONE_HOUR = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return Decimal(value).quantize(ONE_HOUR, rounding=ROUND_HALF_UP)


# ---------- 班次模型 ----------
DAY_TYPE_WORK = "work"
DAY_TYPE_REST = "rest"
DAY_TYPE_HOLIDAY = "holiday"


@dataclass(frozen=True)
class ShiftSegment:
    """班次中的一个时段。"""

    start_minute: int   # 从 00:00 起的分钟数
    end_minute: int
    kind: str = "work"  # work / rest

    @property
    def minutes(self) -> int:
        """时段长度。跨日时段（end <= start）按跨到次日计算。"""
        if self.end_minute > self.start_minute:
            return self.end_minute - self.start_minute
        # 跨日：如 23:00(1380) → 07:00(420)，长度为 1440-1380+420 = 480
        return (24 * 60) - self.start_minute + self.end_minute


@dataclass(frozen=True)
class Shift:
    """班次模型。

    支持**跨日班次**（如 23:00–07:00，结束分钟 < 开始分钟）。
    跨日班次的归属工作日固定为其开始日（INV-005）。
    """

    code: str
    name: str
    segments: tuple[ShiftSegment, ...]
    day_type: str = DAY_TYPE_WORK
    flexible_minutes: int = 0
    latest_arrival: int | None = None
    selected_arrival: int | None = None
    irregular: bool = False
    punch_required: bool = True

    @property
    def is_cross_day(self) -> bool:
        """是否跨日：存在时长需要跨到次日的时段。"""
        return any(s.end_minute >= 1440 or (s.end_minute <= s.start_minute and s.end_minute != s.start_minute)
                   for s in self.segments)

    @property
    def work_minutes(self) -> int:
        """净工作时长 = kind == "work" 的时段长度之和。

        注意：休息时段（kind == "rest"）本身就不计入 work 之和，
        **不需要也不应再额外扣减**——那会导致重复扣减，
        把 09:00-18:00 含 1 小时午休的班次算成 7 小时（服务器实测发现）。
        """
        return sum(s.minutes for s in self.segments if s.kind == "work")

    @property
    def standard_hours(self) -> Decimal:
        return _q2(Decimal(self.work_minutes) / Decimal(60))


def flexible_shift(shift, arrival, expected_arrival=None):
    """按到岗时间顺延工作段，午休等固定休息时段仍按原时刻。"""
    if shift is None or not shift.flexible_minutes or arrival is None:
        return shift
    first = next(s.start_minute for s in shift.segments if s.kind == 'work')
    expected = first if expected_arrival is None else expected_arrival
    delay = max(0, arrival - expected)
    limit = max(expected, first + shift.flexible_minutes)
    if not delay:
        return replace(shift, flexible_minutes=0, latest_arrival=limit, selected_arrival=arrival)
    remaining = shift.work_minutes
    segments = []
    cursor = first + delay
    for rest in (s for s in shift.segments if s.kind == 'rest'):
        if rest.end_minute <= cursor:
            continue
        work = min(remaining, max(0, rest.start_minute - cursor))
        if work:
            segments.append(ShiftSegment(cursor, cursor + work, 'work'))
            remaining -= work
            cursor += work
        if not remaining:
            break
        segments.append(ShiftSegment(max(cursor, rest.start_minute), rest.end_minute, 'rest'))
        cursor = rest.end_minute
    if remaining:
        segments.append(ShiftSegment(cursor, cursor + remaining, 'work'))
    return replace(shift, segments=tuple(segments), flexible_minutes=0, latest_arrival=limit, selected_arrival=arrival)


def minutes_of(hhmm: str) -> int:
    """"08:30" → 510。跨日时允许 "24:00" 或大于 1440 的表示。"""
    hh, mm = hhmm.split(":")
    return int(hh) * 60 + int(mm)


# ---------- 打卡 ----------
@dataclass
class PunchRecord:
    work_date: date
    punch_in_minute: int | None = None
    punch_out_minute: int | None = None


@dataclass
class AttendanceResult:
    """日考勤汇总结果。"""

    work_date: date
    shift_code: str | None
    day_type: str
    standard_minutes: int = 0
    actual_minutes: int = 0
    late_minutes: int = 0
    early_minutes: int = 0
    absent: bool = False
    missing_punch: bool = False
    # 加班三分，独立统计（INV-003）
    workday_ot_minutes: int = 0
    restday_ot_minutes: int = 0
    holiday_ot_minutes: int = 0
    # 请假扣减
    leave_minutes: int = 0
    exception_flags: list[str] = field(default_factory=list)
    normal_time_basis: dict | None = None
    actual_late_minutes: int | None = None
    actual_early_leave_minutes: int | None = None

    @property
    def total_ot_minutes(self) -> int:
        return self.workday_ot_minutes + self.restday_ot_minutes + self.holiday_ot_minutes


@dataclass(frozen=True)
class PunchRule:
    """打卡有效窗口（分钟）。来自考勤规则组配置，不硬编码。"""

    late_tolerance: int = 0       # 迟到容忍
    early_tolerance: int = 0      # 早退容忍
    absent_threshold: int = 480   # 连续未打卡达到该分钟数判定旷工
    late_alert_tolerance: int | None = None
    early_alert_tolerance: int | None = None


def punch_rule_for_shift(shift_row, person_rule=None) -> PunchRule:
    return PunchRule(
        late_tolerance=shift_row.late_tolerance_minutes,
        early_tolerance=shift_row.early_tolerance_minutes,
        late_alert_tolerance=person_rule.late_tolerance if person_rule else None,
        early_alert_tolerance=person_rule.early_tolerance if person_rule else None,
    )


def compute_attendance(
    *,
    work_date: date,
    shift: Shift | None,
    punch: PunchRecord | None,
    rule: PunchRule,
    is_holiday: bool = False,
    leave_minutes: int = 0,
    expected_bounds: tuple[int, int] | None = None,
    irregular_pairs=None, leave_intervals=(),
) -> AttendanceResult:
    """计算单日考勤结果。

    规则：
    - 无排班且无打卡 → 不计考勤（exception_flags 标注）
    - 缺上班卡或下班卡 → missing_punch
    - 迟到/早退按容忍分钟判定
    - 无排班却有打卡 → 按休息日加班计（INV：不静默丢弃工时）
    """
    if punch is not None and shift is not None and shift.punch_required:
        shift = flexible_shift(shift, punch.punch_in_minute)
    day_type = (
        DAY_TYPE_HOLIDAY if is_holiday
        else (shift.day_type if shift else DAY_TYPE_REST)
    )
    result = AttendanceResult(
        work_date=work_date,
        shift_code=shift.code if shift else None,
        day_type=day_type,
        leave_minutes=leave_minutes,
    )

    if shift is None and punch is None:
        result.exception_flags.append("no_schedule")
        return result

    if shift is not None:
        result.standard_minutes = shift.work_minutes

    if shift is not None and shift.work_minutes and (not shift.punch_required or shift.irregular):
        from app.services.leave_work_minutes import work_intervals
        from app.services.overtime_intervals import subtract
        from app.services.irregular_attendance import pairs, net_intervals
        if not shift.punch_required:
            spans = work_intervals(shift)
            result.actual_minutes = max(0, shift.work_minutes - leave_minutes)
            result.normal_time_basis = dict(mode='schedule', intervals=spans, unpaired=False)
        else:
            if irregular_pairs is None:
                events = [] if punch is None else [(v,k) for k,v in (
                    ('punch_in',punch.punch_in_minute),('punch_out',punch.punch_out_minute)) if v is not None]
                irregular_pairs = pairs(events)
            spans, unpaired = irregular_pairs
            from app.services.public_attendance_intervals import intersect
            paid = subtract(net_intervals(shift,spans),intersect(work_intervals(shift),leave_intervals))
            result.actual_minutes = sum(b-a for a,b in paid)
            result.missing_punch = unpaired and shift.work_minutes > leave_minutes
            if result.missing_punch:
                result.exception_flags.append('missing_punch')
            result.normal_time_basis = dict(mode='paired_punches', intervals=spans, unpaired=unpaired)
        return result

    if punch is None or (punch.punch_in_minute is None and punch.punch_out_minute is None):
        if shift is not None:
            result.missing_punch = shift.work_minutes > leave_minutes
            result.actual_minutes = 0
            # 尚未经过HR最终核定，只提示缺卡；有依据的请假不要求补卡。
            if result.missing_punch:
                result.exception_flags.append("missing_punch")
        return result

    # 取实际出勤区间
    ins = [m for m in (punch.punch_in_minute,) if m is not None]
    outs = [m for m in (punch.punch_out_minute,) if m is not None]
    if shift is not None and shift.is_cross_day and ins:
        outs = [m + 1440 if m < min(ins) else m for m in outs]

    if shift is not None:
        first_work = next((s for s in shift.segments if s.kind == "work"), None)
        last_work = next(
            (s for s in reversed(shift.segments) if s.kind == "work"), None
        )
        if first_work and ins:
            start_ref = expected_bounds[0] if expected_bounds else first_work.start_minute
            if shift.latest_arrival is not None:
                start_ref = shift.latest_arrival
            result.actual_late_minutes = max(0, min(ins) - start_ref)
            result.late_minutes = max(0, result.actual_late_minutes - rule.late_tolerance)
            threshold = rule.late_tolerance if rule.late_alert_tolerance is None else rule.late_alert_tolerance
            if result.actual_late_minutes > threshold:
                result.exception_flags.append("late")
        if last_work and outs:
            end_ref = last_work.end_minute
            if last_work.end_minute <= last_work.start_minute:
                end_ref += 24 * 60  # 跨日
            if expected_bounds:
                end_ref = expected_bounds[1]
            result.actual_early_leave_minutes = max(0, end_ref - max(outs))
            result.early_minutes = max(0, result.actual_early_leave_minutes - rule.early_tolerance)
            threshold = rule.early_tolerance if rule.early_alert_tolerance is None else rule.early_alert_tolerance
            if result.actual_early_leave_minutes > threshold:
                result.exception_flags.append("early")
        if (punch.punch_in_minute is None) or (punch.punch_out_minute is None):
            result.missing_punch = True
            result.exception_flags.append("missing_punch")

    # 实际出勤
    if ins and outs:
        span = max(outs) - min(ins)
        if shift is not None and shift.is_cross_day and max(outs) < min(ins):
            # 下班时间点落在次日（未 +24h 表示）
            span += 24 * 60
        # 出勤时长要**扣除班次内的休息时段**。
        # 例：09:00–18:00 含 12:00–13:00 午休，
        # 打 09:00–18:00 的跨度是 540 分钟，扣掉 60 分钟休息后才是 480。
        # 但也**不能**把结果截断到标准工时——超出部分正是加班的来源，
        # 截断会让加班永远算成 0。
        if shift is not None:
            first_in, last_out = min(ins), max(outs)
            rest_inside = 0
            for seg in shift.segments:
                if seg.kind != "rest":
                    continue
                seg_start, seg_end = seg.start_minute, seg.end_minute
                if seg_end <= seg_start:
                    seg_end += 24 * 60
                # 只扣除与出勤区间有重叠的休息时段
                overlap = min(last_out, seg_end) - max(first_in, seg_start)
                if overlap > 0:
                    rest_inside += overlap
            span = max(0, span - rest_inside)

        result.actual_minutes = max(0, span)

    # 加班三分（INV-003：三分必须独立存储）
    if day_type == DAY_TYPE_HOLIDAY:
        # 法定节假日出勤全部计加班（标准工时为 0）
        result.holiday_ot_minutes = result.actual_minutes
    elif day_type == DAY_TYPE_REST:
        # 休息日出勤全部计加班
        result.restday_ot_minutes = result.actual_minutes
    elif result.actual_minutes > result.standard_minutes:
        # 工作日只把超出标准工时的部分计加班
        result.workday_ot_minutes = result.actual_minutes - result.standard_minutes

    if shift is None and result.actual_minutes > 0 and "punch_without_schedule" not in result.exception_flags:
        result.exception_flags.append("punch_without_schedule")

    # 旷工：有排班、标准工时为正、全天无出勤，且**当天无请假**
    if (
        shift is not None
        and result.actual_minutes == 0
        and result.standard_minutes > 0
        and result.leave_minutes == 0
    ):
        result.absent = True
        if "absent" not in result.exception_flags:
            result.exception_flags.append("absent")

    return result


def overtime_multiplier(day_type: str, table: dict[str, Decimal]) -> Decimal:
    """取加班倍率。**从生效日期化的倍率表读取**，不在计算路径硬编码。"""
    key = {
        DAY_TYPE_WORK: "workday",
        DAY_TYPE_REST: "restday",
        DAY_TYPE_HOLIDAY: "holiday",
    }.get(day_type)
    if key is None or key not in table:
        raise ValueError(f"缺少 {day_type} 的加班倍率配置")
    return table[key]


def allocate_annual_leave(
    *, total_minutes: int, used_minutes: int, leave_minutes: int
) -> int:
    """年假扣减：余额不足时返回 0 并由调用方决定是否告警。

    不允许返回负数余额——负余额会导致后续申请反复报错，
    且在工资计算里会变成难以解释的数字。
    """
    remaining = max(0, total_minutes - used_minutes)
    return max(0, min(leave_minutes, remaining))


def working_days_in_month(year: int, month: int, weekends: set[int] | None = None) -> int:
    """统计某月工作日天数（用于 UI 展示与校验）。

    weekends: 周末星期几集合（0=周一 … 6=周日），默认周六周日。
    """
    if weekends is None:
        weekends = {5, 6}
    d = date(year, month, 1)
    count = 0
    while d.month == month:
        if d.weekday() not in weekends:
            count += 1
        d += timedelta(days=1)
    return count
