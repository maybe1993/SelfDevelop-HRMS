"""打卡记录 → 日考勤汇总的编排层。

职责：把数据库里的 PunchRecord 聚合成每天上下班卡，
交给已验证的纯逻辑引擎 compute_attendance 计算，再落 DailyAttendance。

关键难点（都是实际会算错的地方）：
1. **跨日班次**：23:00-07:00 的下班卡落在次日 07:00，
   但归属于**前一日**。按 punch_minute 盲目的"当天最小/最大"会配错。
2. **多次打卡**：同一天可能有补卡、重复上报，取最早上班卡与最晚下班卡。
3. **缺失一侧**：只有下班卡没有上班卡时，不能当成旷工（可能是外部系统只报出下班）。
4. **重算幂等**：同一天重复计算必须得到相同结果（UPSERT，不累加）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from app.services.attendance_rules import (
    PunchRule,
    compute_attendance,
)


@dataclass(frozen=True)
class PunchRow:
    """数据库打卡行的最小表示（避免在本层耦合 ORM）。"""

    work_date: date
    punch_type: str
    punch_minute: int
    external_id: str = ""
    employee_id: int = 0
    source_system: str = ""
    authenticated_device: bool = False
    record_id: int = 0


def is_overnight(punch_minute: int) -> bool:
    """是否属于跨日时段（相对当日 00:00 超过 24 小时）。"""
    return punch_minute >= 1440


def pair_punches(rows: list[PunchRow]) -> tuple[int | None, int | None]:
    """把一天的若干打卡配成 (上班分钟, 下班分钟)。

    规则：
    - 上班卡 = 最早的 punch_in
    - 下班卡 = 最晚的 punch_out
    - 若存在跨日卡（>1440），它一定属于下班侧（跨日班次次日才下班）
    - 只有一侧有卡时返回 None，由上层按 missing_punch 处理而非旷工
    """
    ins = [r.punch_minute for r in rows if r.punch_type == "punch_in"]
    outs = [r.punch_minute for r in rows if r.punch_type == "punch_out"]

    punch_in = min(ins) if ins else None
    punch_out = max(outs) if outs else None

    # 跨日下班卡：若下班分钟超过 1440，折回"当日坐标系"以保持可比较
    # 但仍保留其 >1440 的性质供引擎识别跨日班次。
    return punch_in, punch_out


def build_punches_by_date(
    rows: list[PunchRow],
) -> dict[date, list[PunchRow]]:
    """按考勤日期分组（所有员工混在一起）。

    单员工场景用这个；多员工场景用 build_punches_by_employee。
    """
    grouped: dict[date, list[PunchRow]] = {}
    for r in rows:
        grouped.setdefault(r.work_date, []).append(r)
    return grouped


def build_punches_by_employee(
    rows: list[PunchRow],
) -> dict[tuple[int, date], list[PunchRow]]:
    """按 (员工, 日期) 二级分组。

    重算考勤必须按员工取当日打卡——把所有员工的打卡混在一起算，
    会把 A 员工的班当成 B 员工的出勤。
    """
    grouped: dict[tuple[int, date], list[PunchRow]] = {}
    for r in rows:
        grouped.setdefault((r.employee_id, r.work_date), []).append(r)
    return grouped


def summarize_day(
    *,
    work_date: date,
    rows: list[PunchRow],
    shift,
    rule: PunchRule,
    is_holiday: bool = False,
    leave_minutes: int = 0,
    expected_bounds: tuple[int, int] | None = None,
    leave_intervals=(),
    time_context=None,
    time_blockers=(),
    time_leave=None,
):
    """计算单日汇总并返回 AttendanceResult。

    rows 可为空（当日无打卡）。
    """
    from app.services.attendance_rules import PunchRecord

    if time_context is not None:
        from app.services.daily_time_intervals import require_supported
        leave_intervals = tuple(leave_intervals)
        require_supported(shift, leave_minutes=leave_minutes,
                          leave_intervals=leave_intervals, blockers=time_blockers, verified_leave=time_leave)
        if time_leave is not None:
            if time_leave.wall_minutes != leave_minutes:
                raise ValueError('请假时段与日报计算依据不一致，请由考勤管理员核对。')
            expected_bounds = time_leave.expected_bounds

    punch_in, punch_out = pair_punches(rows) if rows else (None, None)
    if time_context is not None and shift.punch_required and shift.flexible_minutes:
        from app.services.attendance_rules import flexible_shift
        shift = flexible_shift(shift, punch_in, expected_bounds[0] if expected_bounds else None)
    punch = (
        PunchRecord(
            work_date=work_date,
            punch_in_minute=punch_in,
            punch_out_minute=punch_out,
        )
        if (punch_in is not None or punch_out is not None)
        else None
    )

    pairs = None
    if shift is not None and shift.irregular and shift.punch_required:
        from app.services.irregular_attendance import pairs as irregular_pairs
        pairs = ([], True) if time_context is not None else irregular_pairs((r.punch_minute, r.punch_type) for r in rows)
    result = compute_attendance(
        work_date=work_date,
        shift=shift,
        punch=punch,
        rule=rule,
        is_holiday=is_holiday,
        leave_minutes=leave_minutes,
        expected_bounds=expected_bounds, irregular_pairs=pairs, leave_intervals=leave_intervals,
    )
    if time_context is not None:
        from app.services.daily_time_intervals import apply_normal_time
        return apply_normal_time(result, work_date=work_date, shift=shift, rows=rows, context=time_context,
                                 verified_leave=time_leave)
    return result


def days_in_range(start: date, end: date) -> list[date]:
    """闭区间日期列表（含首尾）。用于按月重算。"""
    if end < start:
        return []
    out = []
    cur = start
    while cur <= end:
        out.append(cur)
        cur += timedelta(days=1)
    return out


def overtime_hours(
    *,
    workday_minutes: int,
    restday_minutes: int,
    holiday_minutes: int,
    rate_workday: str,
    rate_restday: str,
    rate_holiday: str,
    hourly_salary: str,
    round_to: str = "0.01",
) -> dict[str, str]:
    """按倍率计算加班费（金额用字符串传递，避免 float 误差）。

    返回各分项与合计，全部为字符串（Decimal 量化后）。
    分开保留三项，便于工资条溯源——HR 需要知道每一部分怎么来的。
    """
    from decimal import Decimal, ROUND_HALF_UP

    def q(v: Decimal) -> Decimal:
        return v.quantize(Decimal(round_to), rounding=ROUND_HALF_UP)

    hw = (Decimal(hourly_salary) * Decimal(workday_minutes) / Decimal(60)
          * Decimal(rate_workday))
    hr = (Decimal(hourly_salary) * Decimal(restday_minutes) / Decimal(60)
          * Decimal(rate_restday))
    hh = (Decimal(hourly_salary) * Decimal(holiday_minutes) / Decimal(60)
          * Decimal(rate_holiday))
    total = hw + hr + hh
    return {
        "workday": str(q(hw)),
        "restday": str(q(hr)),
        "holiday": str(q(hh)),
        "total": str(q(total)),
    }
