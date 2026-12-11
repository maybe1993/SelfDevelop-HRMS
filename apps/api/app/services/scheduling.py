"""排班服务：班次分配与按日重算。

排班的坑：
- 跨月排班、循环排班（做五休二）
- 排班冲突：同一员工同一天被排了两个班次
- 重算幂等：重复计算同一天不能累加（必须 UPSERT）
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal


@dataclass(frozen=True)
class ShiftTemplate:
    """班次模板（来自 DB AttendanceShift）。"""

    id: int
    code: str
    start_minute: int
    end_minute: int
    standard_minutes: int
    crosses_midnight: bool = False
    break_start_minute: int | None = None
    break_end_minute: int | None = None

    def minutes_for(self, work_date: date) -> int:
        """返回该班次在 work_date 的分钟数。

        跨日班次（23:00-07:00）的下半天属于次日，因此归属开始日，
        但当日实际时长仍按完整班次计算（INV-005）。
        """
        span = self.end_minute - self.start_minute
        if span <= 0:
            # 跨日：end < start，+1440 才是真实跨度
            span += 1440
        return span


@dataclass(frozen=True)
class CyclePattern:
    """循环排班模式（如做五休二：7 天里 5 个工作班 + 2 个休息班）。"""

    name: str
    # 索引 0..len-1 对应周期内第 N 天；None 表示休息
    pattern: tuple[int | None, ...]

    def __post_init__(self) -> None:
        if not self.pattern:
            raise ValueError("循环排班模式不能为空")

    def shift_id_for(self, work_date: date, anchor: date, shifts: list[ShiftTemplate]) -> int | None:
        """按周期取当日班次 id。

        anchor 是周期起始日，必须早于或等于 work_date。
        """
        if work_date < anchor:
            raise ValueError("work_date 不能早于周期起始日")
        offset = (work_date - anchor).days % len(self.pattern)
        return self.pattern[offset]


def detect_shift_conflicts(
    assignments: list[tuple[date, int, int]],
) -> list[tuple[date, int, int, int]]:
    """检测排班冲突。

    输入 (work_date, employee_id, shift_id) 列表，
    返回 (work_date, employee_id, shift_id_1, shift_id_2) 冲突列表。

    同一员工同一天被排两个不同班次 = 冲突，必须在保存前拒绝，
    否则出勤时长会按哪个班次算都不确定。
    """
    seen: dict[tuple[date, int], int] = {}
    conflicts: list[tuple[date, int, int, int]] = []
    for work_date, employee_id, shift_id in assignments:
        key = (work_date, employee_id)
        if key in seen and seen[key] != shift_id:
            conflicts.append((work_date, employee_id, seen[key], shift_id))
        else:
            seen.setdefault(key, shift_id)
    return conflicts


def merge_assignments(
    existing: list[tuple[date, int, int]],
    incoming: list[tuple[date, int, int]],
) -> list[tuple[date, int, int]]:
    """合并排班：同一 (日期, 员工) 以新数据覆盖旧的。

    重新导入排班时不能让旧班次残留，否则会出现"看起来排了两个班"。
    """
    merged = {(d, e): s for d, e, s in existing}
    for d, e, s in incoming:
        merged[(d, e)] = s
    return sorted((d, e, s) for (d, e), s in merged.items())


def summary_by_day(results: list) -> dict:
    """把一批日汇总聚合成月度概览（供考勤月报与前端概览卡）。"""
    total_ot = sum(r.total_ot_minutes for r in results)
    workday_ot = sum(r.workday_ot_minutes for r in results)
    restday_ot = sum(r.restday_ot_minutes for r in results)
    holiday_ot = sum(r.holiday_ot_minutes for r in results)
    absent_days = sum(1 for r in results if r.absent)
    late_days = sum(1 for r in results if 'late' in r.exception_flags
                    or (r.actual_late_minutes is None and r.late_minutes > 0))
    missing_days = sum(1 for r in results if r.missing_punch)
    actual_total = sum(r.actual_minutes for r in results)
    standard_total = sum(r.standard_minutes for r in results)
    return {
        "days": len(results),
        "actual_minutes": actual_total,
        "standard_minutes": standard_total,
        "workday_ot_minutes": workday_ot,
        "restday_ot_minutes": restday_ot,
        "holiday_ot_minutes": holiday_ot,
        "total_ot_minutes": total_ot,
        "absent_days": absent_days,
        "late_days": late_days,
        "missing_punch_days": missing_days,
    }


def required_schedule_gaps(employee_ids, dates, assignments, active_shift_ids):
    """每个员工日期都必须明确安排有效班次；休息日不视为缺省排班。"""
    return [(employee_id, day) for employee_id in employee_ids for day in dates
            if assignments.get((employee_id, day)) not in active_shift_ids]
