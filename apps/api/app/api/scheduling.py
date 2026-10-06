"""排班与日考勤汇总 API。

- 班次 CRUD（HR 可配置，不硬编码）
- 排班批量分配（带冲突检测）
- 按日/按月重算考勤汇总（幂等：重复重算结果相同，不累加）

易用性：重算是幂等且可重复执行，HR 改完排班点"重新计算"即可，
不需要担心重复计算把加班天数越加越多。
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.attendance import (
    AttendanceShift,
    DailyAttendance,
    PunchRecord,
    ShiftSchedule,
)
from app.services.attendance_calc import (
    PunchRow,
    build_punches_by_employee,
    days_in_range,
    summarize_day,
)
from app.services.attendance_rules import PunchRule, Shift, ShiftSegment
from app.services.scheduling import detect_shift_conflicts

router = APIRouter(prefix="/api/v1", tags=["attendance"])


# ---------- Schemas ----------
class ShiftCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    start_minute: int = Field(ge=0, le=2880, description="相对 00:00 的分钟数")
    end_minute: int = Field(ge=0, le=2880)
    break_start_minute: int | None = Field(default=None, ge=0, le=2880)
    break_end_minute: int | None = Field(default=None, ge=0, le=2880)
    late_tolerance_minutes: int = Field(default=0, ge=0, le=240)
    early_tolerance_minutes: int = Field(default=0, ge=0, le=240)


class ShiftOut(BaseModel):
    id: int
    code: str
    name: str
    start_minute: int
    end_minute: int
    standard_minutes: int
    crosses_midnight: bool
    break_start_minute: int | None
    break_end_minute: int | None
    late_tolerance_minutes: int
    early_tolerance_minutes: int
    status: str


class AssignRequest(BaseModel):
    shift_id: int
    employee_ids: list[int] = Field(min_length=1, max_length=500)
    start_date: date
    end_date: date


class RecalcRequest(BaseModel):
    start_date: date
    end_date: date
    employee_ids: list[int] | None = None
    use_schedule: bool = Field(
        default=True, description="按 shift_schedule 排班计算；false 用旧的全局默认班次"
    )


# ---------- 工具 ----------
def _to_shift(row: AttendanceShift) -> Shift:
    """DB 行 → 纯逻辑引擎的 Shift。

    跨日班次（end <= start）用同一分钟数的单段表示，引擎内部会 +1440。
    休息时段作为 kind="rest" 段，**不计入** work_minutes（避免重复扣减）。
    """
    return Shift(
        code=row.code,
        name=row.name,
        segments=tuple(
            _split_by_break(
                ShiftCreate(
                    code=row.code, name=row.name,
                    start_minute=row.start_minute, end_minute=row.end_minute,
                    break_start_minute=row.break_start_minute,
                    break_end_minute=row.break_end_minute,
                )
            )
        ),
        day_type="workday",
    )


def _split_by_break(payload: ShiftCreate) -> list[ShiftSegment]:
    """按休息时段把工作段切成多段。

    例：09:00-18:00、午休 12:00-13:00 → [09:00-12:00, 13:00-18:00]，
    净工时 480。休息时段不在班次内（如 12:00-13:00 本身不上班）时原样返回。
    """
    start, end = payload.start_minute, payload.end_minute
    b_start, b_end = payload.break_start_minute, payload.break_end_minute

    if b_start is None or b_end is None or b_end <= b_start:
        return [ShiftSegment(start, end, "work")]

    # 休息时段必须落在班次范围内，否则配置本身有误
    bs, be = max(start, b_start), min(end, b_end)
    if be <= bs:
        return [ShiftSegment(start, end, "work")]

    # 引擎用**两套**机制，二者都必须满足：
    #   1) work_minutes = sum(段.kind=="work")  → 标准工时
    #   2) 实际出勤 = 打卡跨度 − 与 kind=="rest" 段的重叠 → 出勤时长
    # 因此既要把工作段切开（保证 1），也要保留休息段（保证 2）。
    # 只切分不留 rest 段，会让午休不被扣除，出勤凭空多 1 小时。
    segments = []
    if bs > start:
        segments.append(ShiftSegment(start, bs, "work"))
    segments.append(ShiftSegment(bs, be, "rest"))
    if end > be:
        segments.append(ShiftSegment(be, end, "work"))
    return segments


# ---------- 班次 ----------
@router.get("/attendance/shifts", response_model=list[ShiftOut])
async def list_shifts(db: DbSession, principal: CurrentPrincipal) -> list[ShiftOut]:
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")
    rows = (
        await db.execute(select(AttendanceShift).order_by(AttendanceShift.id))
    ).scalars().all()
    return [
        ShiftOut(
            id=r.id, code=r.code, name=r.name,
            start_minute=r.start_minute, end_minute=r.end_minute,
            standard_minutes=r.standard_minutes,
            crosses_midnight=r.crosses_midnight,
            break_start_minute=r.break_start_minute,
            break_end_minute=r.break_end_minute,
            late_tolerance_minutes=r.late_tolerance_minutes,
            early_tolerance_minutes=r.early_tolerance_minutes,
            status=r.status,
        )
        for r in rows
    ]


@router.post("/attendance/shifts", response_model=ShiftOut, status_code=201)
async def create_shift(
    payload: ShiftCreate, db: DbSession, principal: CurrentPrincipal
) -> ShiftOut:
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    exists = (
        await db.execute(
            select(AttendanceShift).where(AttendanceShift.code == payload.code)
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"班次编码「{payload.code}」已存在，请换一个")

    # 跨日：结束 < 开始
    crosses = payload.end_minute <= payload.start_minute

    shift = Shift(
        code=payload.code, name=payload.name,
        segments=(ShiftSegment(payload.start_minute, payload.end_minute, "work"),),
    )
    # 引擎语义：标准工时 = kind=="work" 段之和，rest 段不参与。
    # 因此午休必须体现为"把工作段切开"，而不是附加一个 rest 段
    # ——附加 rest 段不会减少 work 之和，09:00-18:00 仍会被算成 540。
    shift = Shift(
        code=payload.code, name=payload.name,
        segments=tuple(_split_by_break(payload)),
        day_type="workday",
    )
    standard = shift.work_minutes

    row = AttendanceShift(
        code=payload.code, name=payload.name,
        start_minute=payload.start_minute, end_minute=payload.end_minute,
        crosses_midnight=crosses,
        break_start_minute=payload.break_start_minute,
        break_end_minute=payload.break_end_minute,
        standard_minutes=standard,
        late_tolerance_minutes=payload.late_tolerance_minutes,
        early_tolerance_minutes=payload.early_tolerance_minutes,
        status="active",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return ShiftOut(
        id=row.id, code=row.code, name=row.name,
        start_minute=row.start_minute, end_minute=row.end_minute,
        standard_minutes=row.standard_minutes,
        crosses_midnight=row.crosses_midnight,
        break_start_minute=row.break_start_minute,
        break_end_minute=row.break_end_minute,
        late_tolerance_minutes=row.late_tolerance_minutes,
        early_tolerance_minutes=row.early_tolerance_minutes,
        status=row.status,
    )


# ---------- 重算 ----------
@router.post("/attendance/calculate", response_model=dict)
async def recalculate(
    payload: RecalcRequest, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """按日期区间重算日考勤汇总。

    **幂等**：使用 PostgreSQL ON CONFLICT 覆盖写，重复执行结果相同，
    不会像"累加"那样把加班天数越算越多。

    W10 制造业升级（use_schedule=True 默认）：
    - 日类型：holiday_calendar（节假日/调休）优先 → 排班班次 → 周末
    - 每人每天用**自己的排班班次**与容忍参数（倒班场景不再全员一个班次）
    - 已批准请假折算 leave_minutes；请假当天无打卡不算旷工
    - 无排班的员工退回"全局默认班次"（兼容未排班的办公岗）
    """
    if not principal.has_permission("attendance:calculate"):
        raise Forbidden("attendance:calculate")

    if payload.end_date < payload.start_date:
        raise NotFound("结束日期不能早于开始日期")

    from app.api.attendance_schedule import (
        load_approved_leave_minutes,
        load_day_type_map,
    )
    from app.services.attendance_rules import (
        DAY_TYPE_HOLIDAY,
        DAY_TYPE_REST,
    )

    shift_rows = (
        await db.execute(select(AttendanceShift).where(AttendanceShift.status == "active"))
    ).scalars().all()
    default_shift = shift_rows[0] if shift_rows else None
    shifts = {s.id: s for s in shift_rows}

    # 排班计划：区间内 (员工, 日期) → 班次
    schedule_map: dict[tuple[int, date], AttendanceShift] = {}
    if payload.use_schedule:
        sched_rows = (await db.execute(
            select(ShiftSchedule).where(
                ShiftSchedule.work_date >= payload.start_date,
                ShiftSchedule.work_date <= payload.end_date,
            )
        )).scalars().all()
        for s in sched_rows:
            shift = shifts.get(s.shift_id)
            if shift is not None:
                schedule_map[(s.employee_id, s.work_date)] = shift

    # 节假日/调休 → 日期性质
    day_types = await load_day_type_map(db, payload.start_date, payload.end_date)

    # 打卡
    punch_rows = (
        await db.execute(
            select(PunchRecord).where(
                PunchRecord.work_date >= payload.start_date,
                PunchRecord.work_date <= payload.end_date,
            )
        )
    ).scalars().all()

    punch_groups = build_punches_by_employee(
        [
            PunchRow(
                work_date=p.work_date,
                punch_type=p.punch_type,
                punch_minute=p.punch_minute,
                external_id=p.external_id,
                employee_id=p.employee_id,
            )
            for p in punch_rows
        ]
    )

    # 已批准请假：(员工, 日期) → 分钟
    leave_map = await load_approved_leave_minutes(db, payload.start_date, payload.end_date)

    # 取涉及员工
    from app.models.system import Employee

    emp_stmt = select(Employee).where(Employee.status != "left")
    if payload.employee_ids:
        emp_stmt = emp_stmt.where(Employee.id.in_(payload.employee_ids))
    employees = (await db.execute(emp_stmt)).scalars().all()

    computed = 0
    for emp in employees:
        for day in days_in_range(payload.start_date, payload.end_date):
            rows = punch_groups.get((emp.id, day), [])
            shift_row = schedule_map.get((emp.id, day), default_shift)
            shift_obj = _to_shift(shift_row) if shift_row else None
            rule = PunchRule(
                late_tolerance=shift_row.late_tolerance_minutes if shift_row else 0,
                early_tolerance=shift_row.early_tolerance_minutes if shift_row else 0,
            )
            day_type = day_types.get(day)
            # 无排班的休息日：day_type 覆盖班次的 workday 默认
            if shift_obj is not None and day_type is not None:
                shift_obj = Shift(
                    code=shift_obj.code, name=shift_obj.name,
                    segments=shift_obj.segments, day_type=day_type,
                )
            leave_minutes = leave_map.get((emp.id, day), 0)
            result = summarize_day(
                work_date=day, rows=rows, shift=shift_obj, rule=rule,
                is_holiday=(day_type == DAY_TYPE_HOLIDAY),
                leave_minutes=leave_minutes,
            )

            stmt = pg_insert(DailyAttendance).values(
                employee_id=emp.id,
                work_date=day,
                shift_id=shift_row.id if shift_row else None,
                standard_minutes=result.standard_minutes,
                actual_minutes=result.actual_minutes,
                workday_ot_minutes=result.workday_ot_minutes,
                restday_ot_minutes=result.restday_ot_minutes,
                holiday_ot_minutes=result.holiday_ot_minutes,
                late_minutes=result.late_minutes,
                early_leave_minutes=result.early_minutes,
                is_absent=result.absent,
                is_missing_punch=result.missing_punch,
                exceptions=",".join(result.exception_flags) or None,
                leave_minutes=result.leave_minutes,
            )
            # ON CONFLICT 覆盖 → 幂等重算
            stmt = stmt.on_conflict_do_update(
                index_elements=["employee_id", "work_date"],
                set_={
                    "standard_minutes": stmt.excluded.standard_minutes,
                    "actual_minutes": stmt.excluded.actual_minutes,
                    "workday_ot_minutes": stmt.excluded.workday_ot_minutes,
                    "restday_ot_minutes": stmt.excluded.restday_ot_minutes,
                    "holiday_ot_minutes": stmt.excluded.holiday_ot_minutes,
                    "late_minutes": stmt.excluded.late_minutes,
                    "early_leave_minutes": stmt.excluded.early_leave_minutes,
                    "is_absent": stmt.excluded.is_absent,
                    "is_missing_punch": stmt.excluded.is_missing_punch,
                    "exceptions": stmt.excluded.exceptions,
                    "leave_minutes": stmt.excluded.leave_minutes,
                    "shift_id": stmt.excluded.shift_id,
                },
            )
            await db.execute(stmt)
            computed += 1

    await db.commit()
    return {
        "computed_days": computed,
        "start_date": payload.start_date.isoformat(),
        "end_date": payload.end_date.isoformat(),
        "scheduled_employees_days": len(schedule_map),
        "message": f"已重算 {computed} 条日考勤记录（重复执行结果一致）",
    }


@router.get("/attendance/daily", response_model=dict)
async def list_daily(
    db: DbSession,
    principal: CurrentPrincipal,
    start_date: date = Query(...),
    end_date: date = Query(...),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict:
    """日考勤明细列表（前端考勤月报用）。"""
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")

    from sqlalchemy import func

    cond = (
        DailyAttendance.work_date >= start_date,
        DailyAttendance.work_date <= end_date,
    )
    total = (
        await db.execute(
            select(func.count(DailyAttendance.id)).where(*cond)
        )
    ).scalar_one()
    rows = (
        await db.execute(
            select(DailyAttendance)
            .where(*cond)
            .order_by(DailyAttendance.work_date, DailyAttendance.employee_id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "employee_id": r.employee_id,
                "work_date": r.work_date.isoformat(),
                "standard_minutes": r.standard_minutes,
                "actual_minutes": r.actual_minutes,
                "workday_ot_minutes": r.workday_ot_minutes,
                "restday_ot_minutes": r.restday_ot_minutes,
                "holiday_ot_minutes": r.holiday_ot_minutes,
                "late_minutes": r.late_minutes,
                "early_leave_minutes": r.early_leave_minutes,
                "is_absent": r.is_absent,
                "is_missing_punch": r.is_missing_punch,
                "exceptions": r.exceptions,
            }
            for r in rows
        ],
    }
