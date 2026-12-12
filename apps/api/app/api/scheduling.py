"""排班与日考勤汇总 API。

- 班次 CRUD（HR 可配置，不硬编码）
- 排班批量分配（带冲突检测）
- 按日/按月重算考勤汇总（幂等：重复重算结果相同，不累加）

易用性：重算是幂等且可重复执行，HR 改完排班点"重新计算"即可，
不需要担心重复计算把加班天数越加越多。
"""
from __future__ import annotations

from datetime import date, datetime, timezone, timedelta
from dataclasses import replace

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, case
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.login_access import current_login
from app.services.employee_access import employee_access
from app.services.scheduling import required_schedule_gaps
from app.services.leave_work_minutes import leave_minutes_for_shift, split_work_break, work_intervals
from app.services.attendance_punctuality import display_punctuality, presentation
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.attendance import (
    AttendanceImportBatch,
    AttendanceShift,
    AttendanceSpecial,
    DailyAttendance,
    LeaveRecord,
    PunchRecord,
    ShiftSchedule,
)
from app.services.attendance_calc import (
    build_punches_by_employee,
    days_in_range,
    summarize_day,
)
from app.services.attendance_rules import Shift, ShiftSegment, minutes_of, punch_rule_for_shift
from app.services.scheduling import detect_shift_conflicts
from app.services.secondment import attendance_date_scope, attendance_department, require_attendance_dates

router = APIRouter(prefix="/api/v1", tags=["attendance"])


async def _recheck_recalculation_access(request, db, principal, spans):
    # 覆盖输入闸门、员工行锁和最终批量写入的全部等待。
    await db.flush()
    await current_login(request, db, lock=True)
    from app.models.system import Employee
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    access = await employee_access(db, principal)
    await require_attendance_dates(db, access, spans)


async def _recheck_shift_write(request, db, principal):
    # 班次目标行、引用和规则检查的实际等待全部结束后，再确认登录和当前人员范围。
    await db.flush()
    await current_login(request, db, lock=True)
    from app.models.system import Employee
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))


def _recalculation_employment_days(employee, start, end):
    """只计算明确在职的日历日期；旧在职资料缺入职日时不缩小范围。"""
    from app.core.employment_dates import employment_day
    if employee.status == 'left' and (not employee.hire_date or not employee.leave_date):
        raise ValueError('已离职员工的入职或离职日期不完整，请先补齐后重算')
    hire = employment_day(employee.hire_date) if employee.hire_date else None
    leave = employment_day(employee.leave_date) if employee.leave_date else None
    if hire and leave and leave < hire:
        raise ValueError('离职日期早于入职日期，请先核对后重算')
    first = max(start, hire) if hire else start
    last = min(end, leave) if leave else end
    return days_in_range(first, last) if first <= last else []


# ---------- Schemas ----------
class ShiftCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    start_minute: int = Field(ge=0, le=2880, description="相对 00:00 的分钟数")
    end_minute: int = Field(ge=0, le=2880)
    # W13 反馈①：上下班时间归属日（0=当天 1=后一天 -1=前一天）
    start_day_offset: int = Field(default=0, ge=-1, le=1,
                                  description="上班时间归属日：0当天/1后一天/-1前一天")
    end_day_offset: int = Field(default=0, ge=-1, le=1,
                                description="下班时间归属日：0当天/1后一天/-1前一天")
    break_start_minute: int | None = Field(default=None, ge=0, le=2880)
    break_end_minute: int | None = Field(default=None, ge=0, le=2880)
    late_tolerance_minutes: int = Field(default=0, ge=0, le=240)
    early_tolerance_minutes: int = Field(default=0, ge=0, le=240)
    # W11 班次升级（参照 i人事考勤 3.2 多种班次）
    shift_kind: str = Field(
        default="fixed", pattern="^(fixed|flexible|free|rest)$",
        description="fixed固定/flexible弹性/free不定时/rest休",
    )
    punch_required: bool = Field(default=True, strict=True)
    flexible_minutes: int = Field(
        default=0, ge=0, le=480,
        description="弹性宽放分钟数（flexible 班次专用）",
    )
    # 多班段：[{"start":"09:00","end":"12:00","kind":"work","punch":"required"}, ...]
    # 留空 = 沿用旧单段（start/end+break）模型
    segments: list[dict] | None = Field(
        default=None, max_length=10,
        description='多班段 [{"start":"HH:MM","end":"HH:MM","kind":"work|rest",'
                    '"punch":"required|optional"}]',
    )


class ShiftOut(BaseModel):
    id: int
    code: str
    name: str
    start_minute: int
    end_minute: int
    start_day_offset: int = 0
    end_day_offset: int = 0
    standard_minutes: int
    crosses_midnight: bool
    break_start_minute: int | None
    break_end_minute: int | None
    late_tolerance_minutes: int
    early_tolerance_minutes: int
    status: str
    shift_kind: str = "fixed"
    punch_required: bool = True
    flexible_minutes: int = 0
    segments: list[dict] | None = None
    remark: str | None = None
    schedule_warning_check: dict | None = None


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
        default=True, description="必须使用有效排班；false 不再支持"
    )


# ---------- 工具 ----------
from app.services.shift_definition import shift_from_row as _to_shift


def _split_by_break(payload: ShiftCreate) -> list[ShiftSegment]:
    """按休息时段把工作段切成多段。

    例：09:00-18:00、午休 12:00-13:00 → [09:00-12:00, 13:00-18:00]，
    净工时 480。休息时段不在班次内（如 12:00-13:00 本身不上班）时原样返回。
    """
    return split_work_break(payload.start_minute, payload.end_minute,
                            payload.break_start_minute, payload.break_end_minute)


# ---------- 班次 ----------
@router.get("/attendance/shifts", response_model=list[ShiftOut])
async def list_shifts(db: DbSession, principal: CurrentPrincipal) -> list[ShiftOut]:
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")
    rows = (
        await db.execute(select(AttendanceShift).order_by(AttendanceShift.id))
    ).scalars().all()
    return [_shift_out(r) for r in rows]


@router.post("/attendance/shifts", response_model=ShiftOut, status_code=201)
async def create_shift(
    payload: ShiftCreate, request: Request, db: DbSession, principal: CurrentPrincipal
) -> ShiftOut:
    return await _create_or_replace_shift(payload, request, db, principal)


async def _create_or_replace_shift(
    payload: ShiftCreate, request: Request, db: DbSession, principal: CurrentPrincipal, *, replace_id: int | None = None
) -> ShiftOut:
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    exists = (
        await db.execute(
            select(AttendanceShift).where(
                AttendanceShift.code == payload.code,
                AttendanceShift.id != (replace_id or 0),
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"班次编码「{payload.code}」已存在，请换一个")

    if replace_id is not None and "punch_required" not in payload.model_fields_set:
        existing = await db.get(AttendanceShift, replace_id)
        if existing is not None:
            payload = payload.model_copy(update={"punch_required": existing.punch_required})
    try:
        normalized = _to_shift(payload)
    except ValueError as exc:
        raise NotFound(str(exc))
    import json as _json
    segments_json = _json.dumps(payload.segments, ensure_ascii=False) if payload.segments else None
    standard = normalized.work_minutes

    if replace_id is not None:
        row = await db.get(AttendanceShift, replace_id)
        if row is None:
            raise NotFound("班次不存在")
    else:
        row = AttendanceShift(code=payload.code, name=payload.name)

    previous_limits = None
    if replace_id is not None:
        from app.services.attendance_locks import protect_shift
        await protect_shift(db, replace_id)
        from app.services.schedule_edit_window import affects_attendance, check_shift as check_edit_window
        check_hours = affects_attendance(row, payload)
        if check_hours:
            await check_edit_window(db, replace_id)
            from app.services.shift_schedule_warnings import shift_limit_rows
            previous_limits = await shift_limit_rows(db, replace_id)
    row.name = payload.name
    row.start_minute = payload.start_minute
    row.end_minute = payload.end_minute
    row.start_day_offset = payload.start_day_offset
    row.end_day_offset = payload.end_day_offset
    row.crosses_midnight = normalized.is_cross_day
    row.break_start_minute = payload.break_start_minute
    row.break_end_minute = payload.break_end_minute
    row.standard_minutes = 0 if payload.shift_kind == "rest" else standard
    row.late_tolerance_minutes = payload.late_tolerance_minutes
    row.early_tolerance_minutes = payload.early_tolerance_minutes
    row.shift_kind = payload.shift_kind
    row.punch_required = payload.punch_required
    row.flexible_minutes = payload.flexible_minutes
    row.segments_json = segments_json
    row.status = "active"

    if replace_id is None:
        db.add(row)
    else:
        from app.services.schedule_overlap import check_shift
        await check_shift(db, replace_id)
        from app.services.schedule_calendar import check_shift as check_calendar
        await check_calendar(db, replace_id)
        if check_hours:
            from app.services.shift_schedule_warnings import enforce_shift_limits
            await enforce_shift_limits(db, replace_id, before=previous_limits)
    await _recheck_shift_write(request, db, principal)
    warning_check = None
    if replace_id is not None:
        from app.services.shift_schedule_warnings import check
        warning_check = await check(db, principal, replace_id)
    await db.commit()
    await db.refresh(row)
    result = _shift_out(row)
    result.schedule_warning_check = warning_check
    return result


def _shift_out(row: AttendanceShift) -> ShiftOut:
    import json as _json

    return ShiftOut(
        id=row.id, code=row.code, name=row.name,
        start_minute=row.start_minute, end_minute=row.end_minute,
        start_day_offset=row.start_day_offset or 0,
        end_day_offset=row.end_day_offset or 0,
        standard_minutes=0 if row.shift_kind == "rest" else row.standard_minutes,
        crosses_midnight=row.crosses_midnight,
        break_start_minute=row.break_start_minute,
        break_end_minute=row.break_end_minute,
        late_tolerance_minutes=row.late_tolerance_minutes,
        early_tolerance_minutes=row.early_tolerance_minutes,
        status=row.status,
        shift_kind=row.shift_kind or "fixed",
        flexible_minutes=row.flexible_minutes or 0,
        punch_required=row.punch_required,
        segments=_json.loads(row.segments_json) if row.segments_json else None,
        remark=row.remark,
    )


@router.put("/attendance/shifts/{shift_id}", response_model=ShiftOut)
async def update_shift(
    shift_id: int, payload: ShiftCreate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> ShiftOut:
    """修改班次（含多班段/弹性/不定时配置）。"""
    return await _create_or_replace_shift(payload, request, db, principal, replace_id=shift_id)


@router.delete("/attendance/shifts/{shift_id}", response_model=dict)
async def delete_shift(
    shift_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """停用班次（软删：排班历史引用仍在，重算不中断）。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    from app.services.attendance_locks import protect_shift
    await protect_shift(db, shift_id)
    row = await db.get(AttendanceShift, shift_id)
    if row is None:
        raise NotFound("班次不存在")
    if row.status != "disabled":
        from app.services.schedule_edit_window import check_shift as check_edit_window
        await check_edit_window(db, shift_id)
    changed = row.status != "disabled"
    row.status = "disabled"
    from app.services.schedule_calendar import check_shift as check_calendar
    await check_calendar(db, shift_id)
    if changed:
        from app.services.shift_schedule_warnings import enforce_shift_limits
        await enforce_shift_limits(db, shift_id)
    await _recheck_shift_write(request, db, principal)
    from app.services.shift_schedule_warnings import check
    warning_check = await check(db, principal, shift_id)
    await db.commit()
    return {"message": f"班次「{row.name}」已停用（排班历史保留）。", "schedule_warning_check": warning_check}


@router.post("/attendance/shifts/{shift_id}/enable", response_model=dict)
async def enable_shift(
    shift_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """重新启用已停用的班次（W14 反馈②：停用后可恢复）。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    from app.services.attendance_locks import protect_shift
    await protect_shift(db, shift_id)
    row = await db.get(AttendanceShift, shift_id)
    if row is None:
        raise NotFound("班次不存在")
    try:
        _to_shift(row)
    except ValueError as exc:
        raise NotFound(str(exc))
    if row.status == "active":
        from app.services.schedule_calendar import check_shift as check_calendar
        await check_calendar(db, shift_id)
        await _recheck_shift_write(request, db, principal)
        from app.services.shift_schedule_warnings import check
        warning_check = await check(db, principal, shift_id)
        await db.commit()
        return {"id": row.id, "message": f"班次「{row.name}」已是启用状态，本次未重复处理。", "idempotent": True, "schedule_warning_check": warning_check}
    from app.services.schedule_edit_window import check_shift as check_edit_window
    await check_edit_window(db, shift_id)
    row.status = "active"
    from app.services.shift_schedule_warnings import enforce_shift_limits
    await enforce_shift_limits(db, shift_id)
    from app.services.schedule_calendar import check_shift as check_calendar
    await check_calendar(db, shift_id)
    await _recheck_shift_write(request, db, principal)
    from app.services.shift_schedule_warnings import check
    warning_check = await check(db, principal, shift_id)
    await db.commit()
    return {"id": row.id, "message": f"班次「{row.name}」已启用，可重新排班。", "idempotent": False, "schedule_warning_check": warning_check}


# ---------- 重算 ----------
@router.post("/attendance/calculate", response_model=dict)
async def recalculate(
    payload: RecalcRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """按日期区间重算日考勤汇总。

    **幂等**：使用 PostgreSQL ON CONFLICT 覆盖写，重复执行结果相同，
    不会像"累加"那样把加班天数越算越多。

    W10 制造业升级（use_schedule=True 默认）：
    - 日类型：holiday_calendar（节假日/调休）优先 → 排班班次 → 周末
    - 每人每天用**自己的排班班次**与容忍参数（倒班场景不再全员一个班次）
    - 已批准请假折算 leave_minutes；请假当天无打卡不算旷工
    - 所有目标员工的在职日期必须有有效排班；休息日也须安排休息班，缺少时整批暂停
    """
    if not principal.has_permission("attendance:calculate"):
        raise Forbidden("attendance:calculate")

    if payload.end_date < payload.start_date:
        raise NotFound("结束日期不能早于开始日期")

    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    from app.models.system import Employee
    access = await employee_access(db, principal)
    emp_stmt = select(Employee)
    if payload.employee_ids is not None:
        if not payload.employee_ids:
            raise NotFound("请选择需要重算的员工")
        await require_attendance_dates(db, access, [(employee_id, payload.start_date, payload.end_date)
                                                    for employee_id in payload.employee_ids])
        emp_stmt = emp_stmt.where(Employee.id.in_(payload.employee_ids))
    employees = (await db.execute(emp_stmt)).scalars().all()
    requested_ids = [e.id for e in employees]
    spans = [(employee_id, payload.start_date, payload.end_date) for employee_id in requested_ids]
    await require_attendance_dates(db, access, spans)
    if not payload.use_schedule:
        raise NotFound("重算必须使用排班，请先为所有目标日期安排班次；休息日安排休息班。")
    from app.services.attendance_locks import recalculation_exclusions
    exclusions = await recalculation_exclusions(db, [e.id for e in employees], payload.start_date, payload.end_date)
    skipped = [dict(employee_id=e.id, employee_no=e.employee_no, employee_name=e.name,
                    locked_periods=exclusions[e.id]) for e in employees if e.id in exclusions]
    employees = [e for e in employees if e.id not in exclusions]
    if not employees:
        await _recheck_recalculation_access(request, db, principal, spans)
        await db.commit()
        return dict(computed_days=0, start_date=str(payload.start_date), end_date=str(payload.end_date),
                    scheduled_employees_days=0, skipped_locked_employees=skipped,
                    message=f"本次未重算：已跳过 {len(skipped)} 位已锁定员工，原考勤结果保留。" if skipped else "没有需要重算的员工。")

    from app.services.attendance_freshness import lock_employees, events, revision
    employees = await lock_employees(db, [e.id for e in employees])
    # 任职日期须在拿到员工锁后读取，不能沿用等待前的离职状态和日期。
    employee_dates = {}
    for employee in employees:
        try:
            employee_dates[employee.id] = _recalculation_employment_days(
                employee, payload.start_date, payload.end_date)
        except (ValueError, TypeError, OverflowError) as exc:
            raise NotFound(f'{employee.employee_no}：{exc}。本次整批未重算') from None
    required_keys = {(eid, day) for eid, dates in employee_dates.items() for day in dates}
    employees = [employee for employee in employees if employee_dates[employee.id]]
    if not employees:
        await _recheck_recalculation_access(request, db, principal, spans)
        await db.commit()
        return dict(computed_days=0, start_date=str(payload.start_date), end_date=str(payload.end_date),
                    scheduled_employees_days=0, skipped_locked_employees=skipped,
                    message='所选日期没有需要重算的在职日期，原考勤结果保留。')
    basis_changes = await events(db, [e.id for e in employees], payload.start_date, payload.end_date)
    from app.services.attendance_inputs import signatures
    from app.services.attendance_punch_tolerance import load_active_tolerances
    employee_ids = [e.id for e in employees]
    try:
        punch_tolerances = await load_active_tolerances(db, employee_ids, payload.start_date, payload.end_date)
    except ValueError as exc:
        raise NotFound(f'{exc} 本次整批未重算。') from None
    input_signatures, _ = await signatures(
        db, employee_ids, payload.start_date, payload.end_date, punch_tolerances=punch_tolerances)
    from app.api.attendance_schedule import (
        load_approved_leave_intervals,
        load_day_type_map,
    )
    from app.services.attendance_rules import (
        DAY_TYPE_HOLIDAY,
        DAY_TYPE_REST,
    )

    shift_rows = (
        await db.execute(select(AttendanceShift).where(AttendanceShift.status == "active"))
    ).scalars().all()
    shifts = {s.id: s for s in shift_rows}

    # 授权检查完成后再核对全批排班；任何缺失均在写入前拒绝。
    sched_rows = (await db.execute(select(ShiftSchedule).where(
        ShiftSchedule.employee_id.in_([e.id for e in employees]),
        ShiftSchedule.work_date >= payload.start_date,
        ShiftSchedule.work_date <= payload.end_date,
    ))).scalars().all()
    schedule_map = {(s.employee_id, s.work_date): shifts[s.shift_id]
                    for s in sched_rows if s.shift_id in shifts and (s.employee_id, s.work_date) in required_keys}
    missing = [key for emp in employees for key in required_schedule_gaps(
        [emp.id], employee_dates[emp.id],
        {(s.employee_id, s.work_date): s.shift_id for s in sched_rows}, set(shifts))]
    if missing:
        employee_id, day = missing[0]
        emp = next(emp for emp in employees if emp.id == employee_id)
        raise NotFound(f"有 {len(missing)} 个员工日期缺少有效排班（如 {emp.employee_no} {day.isoformat()}）。"
                       "本次未重算，请先补齐排班；停用班次需更换，休息日也要安排休息班。")

    try:
        normalized_shifts = {row.id: _to_shift(row) for row in schedule_map.values()}
    except ValueError as exc:
        raise NotFound(f"班次无法计算：{exc}。本次未重算，请先核对班次")

    # 节假日/调休 → 日期性质
    day_types = await load_day_type_map(db, payload.start_date, payload.end_date)

    from app.services.leave_work_minutes import leave_intervals_on_axis
    from app.services.punch_selection import from_record, regular_selection

    # 打卡
    punch_rows = (
        await db.execute(
            select(PunchRecord, AttendanceImportBatch.authenticated_device)
            .outerjoin(AttendanceImportBatch, PunchRecord.import_batch_id == AttendanceImportBatch.id)
            .where(
                PunchRecord.employee_id.in_([e.id for e in employees]),
                PunchRecord.work_date.between(payload.start_date, payload.end_date),
                PunchRecord.effective(),
            )
        )
    ).all()
    punch_groups = build_punches_by_employee([from_record(p, device) for p, device in punch_rows])
    raw_punch_groups = {}
    for record, _ in punch_rows:
        raw_punch_groups.setdefault((record.employee_id, record.work_date), []).append(record)

    # 已批准请假连续区间；先算完并核对全批，再写入。
    employee_ids = [e.id for e in employees]
    leave_map = await load_approved_leave_intervals(db, payload.start_date, payload.end_date, employee_ids)

    from app.services import overtime_execution
    try:
        execution_states = await overtime_execution.states(db)
    except (ValueError, TypeError, KeyError) as exc:
        raise NotFound(f"加班规则无法核对：{exc}。本次未重算")
    execution_blockers = await overtime_execution.blockers(db,[e.id for e in employees],payload.start_date,payload.end_date) if execution_states else {}
    from app.services.overtime_approved_inputs import load as load_overtime_approved_inputs
    approved_inputs=await load_overtime_approved_inputs(db,employee_ids,payload.start_date,payload.end_date) if any(overtime_execution.uses_approval(r.snapshot['judge_mode']) for r,e in execution_states) else {}
    from app.services.day_policy_context import load as load_ownership
    try:ownership=await load_ownership(db,[e.id for e in employees],payload.start_date,payload.end_date,execution_states) if execution_states else {}
    except (ValueError,TypeError,KeyError):raise NotFound('跨天归属方案无法核对，本次整批未重算，请联系管理员') from None
    from app.services import day_assignment_context
    try:
        assignments = await day_assignment_context.load(
            db, employee_ids, payload.start_date, payload.end_date, leave_map=leave_map)
    except (ValueError,TypeError,KeyError):
        raise NotFound('考勤归属方案无法核对，本次整批未重算，请联系管理员') from None
    from app.services.outing_execution import context as outing_context
    try:
        outing_results=await outing_context(db,employee_ids,payload.start_date,payload.end_date)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise NotFound(f'外出计时方案无法核对：{exc}。本次整批未重算') from None
    for (eid,day),value in outing_results.items():
        if value.get('error'):
            raise NotFound(f'{day}员工#{eid}外出计时待核对：{value["error"]}。本次整批未重算')
    from app.services.trip_execution import context as trip_context
    try:
        trip_results=await trip_context(db,employee_ids,payload.start_date,payload.end_date)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise NotFound(f'出差计时方案无法核对：{exc}。本次整批未重算') from None
    for (eid,day),value in trip_results.items():
        if value.get('error'):
            raise NotFound(f'{day}员工#{eid}出差计时待核对：{value["error"]}。本次整批未重算')
    from app.services.exempt_execution import context as exempt_context
    try:exempt_results=await exempt_context(db,employee_ids,payload.start_date,payload.end_date)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise NotFound(f'豁免考勤无法核对：{exc}。本次整批未重算') from None
    for (eid,day),value in exempt_results.items():
        if value.get('error'):raise NotFound(f'{day}员工#{eid}豁免考勤待核对：{value["error"]}。本次整批未重算')
    from app.services.public_attendance_execution import context as public_context
    try:public_results=await public_context(db,employee_ids,payload.start_date,payload.end_date)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise NotFound(f'公出出勤无法核对：{exc}。本次整批未重算') from None
    for (eid,day),value in public_results.items():
        if value.get('error'):raise NotFound(f'{day}员工#{eid}公出出勤待核对：{value["error"]}。本次整批未重算')
    from app.services.daily_time_intervals import context_for_day, history_records
    time_histories = await history_records(db, employee_ids, payload.start_date, payload.end_date)
    time_contexts = {}
    time_employee_numbers = {employee.id: employee.employee_no for employee in employees}
    for eid, day in sorted(required_keys):
        try:
            history = time_histories.get((eid, day))
            context = context_for_day(history, raw_punch_groups.get((eid, day), []), day)
        except ValueError as exc:
            raise NotFound(f'{day} 工号{time_employee_numbers[eid]}的打卡时间待核对：{exc}。本次整批未重算') from None
        if context is not None:
            time_contexts[eid, day] = context
    time_specials = {}
    time_leave_sources = None
    if time_contexts:
        from app.services.daily_timezone_leaves import load as load_time_leaves
        time_leave_sources = await load_time_leaves(db, sorted({eid for eid, _ in time_contexts}),
                                                   payload.start_date, payload.end_date)
        # 即使专项尚未启用计时，也不能把已批准来源静默交回旧时间算法。
        for model in (AttendanceSpecial,):
            approved = (await db.scalars(select(model).where(model.employee_id.in_(employee_ids),
                model.status == 'approved', model.start_date <= payload.end_date + timedelta(days=1),
                model.end_date >= payload.start_date))).all()
            for record in approved:
                first, last = max(record.start_date - timedelta(days=1), payload.start_date), min(record.end_date, payload.end_date)
                for day in days_in_range(first, last):
                    key = (record.employee_id, day)
                    if key not in time_contexts:
                        continue
                    work = work_intervals(normalized_shifts[schedule_map[key].id])
                    a = (record.start_date-day).days*1440 + record.start_minute
                    b = (record.end_date-day).days*1440 + record.end_minute
                    if b <= a or any(a < y and b > x for x, y in work) or not work:
                        time_specials.setdefault(key, []).append((record.special_type, record.id))
    computed = 0
    calculations = []
    for emp in employees:
        for day in employee_dates[emp.id]:
            try:assignment_basis=day_assignment_context.basis(assignments.get((emp.id,day)))
            except (ValueError,TypeError,KeyError) as exc:
                raise NotFound(f'{emp.employee_no} {day}归属无法核对：{exc}。本次整批未重算') from None
            rows = punch_groups.get((emp.id, day), [])
            shift_row = schedule_map[(emp.id, day)]
            shift_obj = normalized_shifts[shift_row.id]
            rule = punch_rule_for_shift(shift_row, punch_tolerances.get((emp.id, day)))
            day_type = day_types.get(day)
            # 无排班的休息日：day_type 覆盖班次的 workday 默认
            if shift_obj is not None and day_type is not None:
                if shift_row.shift_kind == "rest" and day_type != DAY_TYPE_HOLIDAY:
                    day_type = DAY_TYPE_REST
                shift_obj = replace(shift_obj, day_type=day_type)
            try:
                if (emp.id, day) in time_contexts:
                    from app.services.daily_time_intervals import require_supported
                    require_supported(shift_obj)
                from app.services.punch_selection import shift_for_cards
                if shift_obj.flexible_minutes and shift_obj.punch_required:
                    shift_obj = shift_for_cards(day, shift_obj, rows, leave_map.get(emp.id, []))
                    if shift_obj.is_cross_day:
                        policies = (assignment_basis or {}).get('versions', [])
                        if not {'schedule','punch'} <= {p['scenario'] for p in policies}:
                            raise ValueError('弹性班顺延后跨天，请在考勤设置核对排班和打卡的归属方案，再重新计算。')
                if (shift_obj.irregular or not shift_obj.punch_required) and (
                        shift_obj.is_cross_day or any(r.punch_minute >= 1440 for r in rows)):
                    refs = {p['scenario']: p.get('method') for p in (assignment_basis or {}).get('versions', [])}
                    if refs.get('schedule') != 'schedule_day' or (rows and refs.get('punch') != 'provided_work_date'):
                        raise ValueError('请在考勤设置中确认跨夜排班和实际打卡的归属，再重新计算')
                leave_minutes = leave_minutes_for_shift(day, shift_obj, leave_map.get(emp.id, []))
                time_leave = None
                if (emp.id, day) in time_contexts:
                    from app.services.daily_timezone_leaves import for_day as time_leave_for_day
                    time_leave = time_leave_for_day(time_leave_sources, emp.id, day, shift_obj,
                                                    time_contexts[emp.id, day].local_timezone)
            except ValueError as exc:
                raise NotFound(str(exc))
            try:
                normal_rows, expected, selection = regular_selection(
                    rows, day, shift_obj, leave_map.get(emp.id, []), leave_minutes)
            except ValueError as exc:
                raise NotFound(f"{emp.employee_no} {day} 选卡无法完成：{exc}。本次整批未重算") from None
            time_blockers = []
            if (emp.id, day) in time_contexts:
                scene = {'work': 'workday', 'rest': 'restday', 'holiday': 'holiday'}.get(shift_obj.day_type)
                timed_approval = any(overtime_execution.matches(row, emp.id, day)
                    and row.snapshot['rule_type'] == scene and overtime_execution.uses_approval(row.snapshot['judge_mode'])
                    for row, _ in execution_states)
                source = overtime_execution.approved_source(approved_inputs, ownership, emp.id, day)
                trusted = {record['record_id'] for record in source['records'] if record['status'] == 'approved'} if timed_approval else set()
                time_blockers.extend(kind for kind, record_id in time_specials.get((emp.id, day), [])
                                     if kind != 'overtime' or record_id not in trusted)
                if any((emp.id, day) in entries for entries in
                       (outing_results, trip_results, exempt_results, public_results)):
                    time_blockers.append('coverage')
            try:
                result = summarize_day(
                    work_date=day, rows=normal_rows, shift=shift_obj, rule=rule,
                    is_holiday=(day_type == DAY_TYPE_HOLIDAY),
                    leave_minutes=leave_minutes,
                    expected_bounds=expected,
                    leave_intervals=leave_intervals_on_axis(day, leave_map.get(emp.id, [])),
                    time_context=time_contexts.get((emp.id, day)), time_blockers=time_blockers,
                    time_leave=time_leave,
                )
            except ValueError as exc:
                raise NotFound(f'{emp.employee_no} {day}时区考勤待核对：{exc}。本次整批未重算') from None
            if rows and not normal_rows:
                result.missing_punch = False

            try:
                ot_basis = overtime_execution.apply(result, rows, shift_obj, execution_states, execution_blockers,
                    emp.id, day, approved_inputs, ownership, time_context=time_contexts.get((emp.id, day)))
            except (ValueError, TypeError, KeyError) as exc:
                raise NotFound(f"{emp.employee_no} {day}加班无法计算：{exc}。本次整批未重算")
            from app.services.public_attendance_result import calculate as public_calculate
            try:public_result,public_basis=public_calculate(result,public_results.get((emp.id,day)))
            except (ValueError,TypeError,KeyError,AttributeError) as exc:raise NotFound(f'{day}公出出勤待核对：{exc}。本次整批未重算') from None
            calculations.append((emp, day, shift_row, result, ot_basis, assignment_basis, selection,public_result,public_basis))

    from app.services.comp_credit import sync_daily_credits
    try:
        await sync_daily_credits(db, [(emp.id, day, basis) for emp, day, _, _, basis, *_ in calculations],
                                 principal.user_id, actual_minutes={(emp.id, day):result.total_ot_minutes
                                 for emp, day, _, result, *_ in calculations})
    except ValueError as exc:
        raise NotFound(f'调休转入需核对：{exc} 本次整批未重算。') from None

    for emp, day, shift_row, result, ot_basis, assignment_basis, selection,public_result,public_basis in calculations:
        from app.services.exempt_attendance_result import calculate as exempt_calculate
        exemption = exempt_results.get((emp.id, day))
        exempt_result,exempt_basis=exempt_calculate(result, exemption)
        stmt = pg_insert(DailyAttendance).values(
            public_result=public_result,public_basis=public_basis,
            exempt_result=exempt_result,exempt_basis=exempt_basis,
            basis_event_id=revision(basis_changes, emp.id, day),
            input_signature=input_signatures[(emp.id,day)],
            calculated_at=datetime.now(timezone.utc),
            trip_minutes=trip_results.get((emp.id,day),{}).get('minutes'),
            trip_basis=trip_results.get((emp.id,day),{}).get('basis'),
            outing_minutes=outing_results.get((emp.id,day),{}).get('minutes'),
            outing_basis=outing_results.get((emp.id,day),{}).get('basis'),
            overtime_basis=ot_basis,
            day_ownership_basis=assignment_basis,
            punch_selection_basis=selection or None,
            normal_time_basis=result.normal_time_basis,
            rule_version=overtime_execution.reference(ot_basis),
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
            actual_late_minutes=result.actual_late_minutes,
            actual_early_leave_minutes=result.actual_early_leave_minutes,
            is_absent=result.absent,
            is_missing_punch=result.missing_punch,
            exceptions=",".join(result.exception_flags) or None,
            leave_minutes=result.leave_minutes,
        )
        # ON CONFLICT 覆盖 → 幂等重算
        stmt = stmt.on_conflict_do_update(
            index_elements=["employee_id", "work_date"],
            set_={
                "public_result": stmt.excluded.public_result,
                "public_basis": stmt.excluded.public_basis,
                "exempt_result": stmt.excluded.exempt_result,
                "exempt_basis": stmt.excluded.exempt_basis,
                "trip_minutes": stmt.excluded.trip_minutes,
                "trip_basis": stmt.excluded.trip_basis,
                "outing_minutes": stmt.excluded.outing_minutes,
                "outing_basis": stmt.excluded.outing_basis,
                "overtime_basis": stmt.excluded.overtime_basis,
                "day_ownership_basis": stmt.excluded.day_ownership_basis,
                "punch_selection_basis": stmt.excluded.punch_selection_basis,
                "normal_time_basis": stmt.excluded.normal_time_basis,
                "rule_version": stmt.excluded.rule_version,
                "basis_event_id": stmt.excluded.basis_event_id,
                "input_signature": stmt.excluded.input_signature,
                "calculated_at": stmt.excluded.calculated_at,
                "standard_minutes": stmt.excluded.standard_minutes,
                "actual_minutes": stmt.excluded.actual_minutes,
                "workday_ot_minutes": stmt.excluded.workday_ot_minutes,
                "restday_ot_minutes": stmt.excluded.restday_ot_minutes,
                "holiday_ot_minutes": stmt.excluded.holiday_ot_minutes,
                "late_minutes": stmt.excluded.late_minutes,
                "early_leave_minutes": stmt.excluded.early_leave_minutes,
                "actual_late_minutes": stmt.excluded.actual_late_minutes,
                "actual_early_leave_minutes": stmt.excluded.actual_early_leave_minutes,
                "is_absent": stmt.excluded.is_absent,
                "is_missing_punch": stmt.excluded.is_missing_punch,
                "exceptions": stmt.excluded.exceptions,
                "leave_minutes": stmt.excluded.leave_minutes,
                "shift_id": stmt.excluded.shift_id,
            },
        )
        await db.execute(stmt)
        computed += 1

    await _recheck_recalculation_access(request, db, principal, spans)
    await db.commit()
    return {
        "computed_days": computed,
        "start_date": payload.start_date.isoformat(),
        "end_date": payload.end_date.isoformat(),
        "scheduled_employees_days": len(schedule_map),
        "skipped_locked_employees": skipped,
        "message": f"已重算 {computed} 条日考勤记录" + (f"；跳过 {len(skipped)} 位已锁定员工，原考勤结果保留。" if skipped else "（重复执行结果一致）"),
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

    access = await employee_access(db, principal)
    cond = (
        attendance_date_scope(access, DailyAttendance.employee_id, DailyAttendance.work_date),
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

    from app.services.attendance_freshness import status
    _,pending = await status(db, [r.employee_id for r in rows], start_date, end_date)
    return {
        "total": total,
        "items": [
            {
                "needs_recalculation": bool(pending.get((r.employee_id,r.work_date))),
                "recalculation_message": pending.get((r.employee_id,r.work_date)),
                "id": r.id,
                "employee_id": r.employee_id,
                "work_date": r.work_date.isoformat(),
                "standard_minutes": r.standard_minutes,
                "actual_minutes": r.actual_minutes,
                **presentation(r),
            "outing_minutes": r.outing_minutes,
            "trip_minutes": r.trip_minutes,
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


@router.get("/attendance/records", response_model=dict)
async def list_all_records(
    db: DbSession,
    principal: CurrentPrincipal,
    start_date: date = Query(...),
    end_date: date = Query(...),
    keyword: str | None = Query(default=None, max_length=64),
    employee_id: int | None = Query(default=None),
    exception_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict:
    """全员考勤记录（W11 用户反馈⑩）：跨员工的日考勤总表。

    与 /attendance/daily 的区别：本端点带出**员工姓名/工号/部门**，
    支持关键字搜索与"只看异常"过滤——HR 处理考勤异常时不需要
    先去花名册查工号再回来对照。
    """
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")

    from app.models.system import Department, Employee

    access = await employee_access(db, principal)
    cond = [
        attendance_date_scope(access, DailyAttendance.employee_id, DailyAttendance.work_date),
        DailyAttendance.work_date >= start_date,
        DailyAttendance.work_date <= end_date,
    ]
    if employee_id is not None:
        cond.append(DailyAttendance.employee_id == employee_id)
    if keyword:
        like = f"%{keyword}%"
        cond.append(or_(Employee.name.ilike(like), Employee.employee_no.ilike(like)))

    if exception_only:
        value=case((DailyAttendance.closing_result.is_not(None),DailyAttendance.closing_result),(DailyAttendance.public_result.is_not(None),DailyAttendance.public_result),else_=DailyAttendance.exempt_result)
        cond.append(or_(
            func.coalesce(value['is_absent'].as_boolean(), DailyAttendance.is_absent),
            func.coalesce(value['is_missing_punch'].as_boolean(), DailyAttendance.is_missing_punch),
            and_(DailyAttendance.actual_late_minutes.is_(None), DailyAttendance.actual_early_leave_minutes.is_(None),
                 func.coalesce(value['late_minutes'].as_integer(), DailyAttendance.late_minutes) > 0),
            and_(DailyAttendance.actual_late_minutes.is_(None), DailyAttendance.actual_early_leave_minutes.is_(None),
                 func.coalesce(value['early_leave_minutes'].as_integer(), DailyAttendance.early_leave_minutes) > 0),
            case((value.is_not(None), func.coalesce(value['exceptions'].as_string(), '')),
                 else_=func.coalesce(DailyAttendance.exceptions, '')) != '',
        ))

    total = (
        await db.execute(
            select(func.count(DailyAttendance.id))
            .join(Employee, Employee.id == DailyAttendance.employee_id)
            .where(*cond)
        )
    ).scalar_one()

    stmt = (
        select(DailyAttendance, Employee, Department)
        .join(Employee, Employee.id == DailyAttendance.employee_id)
        .outerjoin(Department, Department.id == attendance_department(
            DailyAttendance.employee_id, DailyAttendance.work_date, Employee.department_id))
        .where(*cond)
        .order_by(DailyAttendance.work_date.desc(), Employee.employee_no)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).all()

    from app.services.attendance_freshness import status
    _,pending = await status(db, [r.employee_id for r, _, _ in rows], start_date, end_date)
    items = []
    for r, e, d in rows:
        items.append({
            "needs_recalculation": bool(pending.get((r.employee_id,r.work_date))),
            "recalculation_message": pending.get((r.employee_id,r.work_date)),
            "id": r.id,
            "employee_id": r.employee_id,
            "employee_name": e.name,
            "employee_no": e.employee_no,
            "department_name": d.name if d else None,
            "work_date": r.work_date.isoformat(),
            "standard_minutes": r.standard_minutes,
            "actual_minutes": r.actual_minutes,
            **presentation(r),
            "outing_minutes": r.outing_minutes,
            "trip_minutes": r.trip_minutes,
            "workday_ot_minutes": r.workday_ot_minutes,
            "restday_ot_minutes": r.restday_ot_minutes,
            "holiday_ot_minutes": r.holiday_ot_minutes,
            "late_minutes": r.late_minutes,
            "early_leave_minutes": r.early_leave_minutes,
            "leave_minutes": r.leave_minutes,
            "is_absent": r.is_absent,
            "is_missing_punch": r.is_missing_punch,
            "exceptions": r.exceptions,
        })

    return {"total": total, "items": items}


# ---------- W12 用户反馈⑫⑬：考勤记录分类 + 考勤日报 ----------

SPECIAL_TYPE_LABELS: dict[str, str] = {
    "overtime": "加班",
    "business_trip": "出差",
    "outing": "外出",
    "compensatory": "调休",
}


def _fmt_minute(m: int | None) -> str:
    """分钟数 → HH:MM。"""
    if m is None:
        return "-"
    m = max(0, min(1439, m))
    return f"{m // 60:02d}:{m % 60:02d}"

def _fmt_relative_minute(m: int | None) -> str:
    if m is None:return '-'
    offset,clock=divmod(m,1440)
    prefix='' if offset==0 else '次日 ' if offset==1 else '前一日 ' if offset==-1 else f'{offset}天后 '
    return prefix+f'{clock//60:02d}:{clock%60:02d}'



@router.get("/attendance/special-records", response_model=dict)
async def list_special_records(
    db: DbSession,
    principal: CurrentPrincipal,
    special_type: str = Query(..., pattern="^(overtime|business_trip|outing|compensatory)$"),
    start_date: date = Query(...),
    end_date: date = Query(...),
    keyword: str | None = Query(default=None, max_length=64),
    employee_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
) -> dict:
    """考勤专项记录（按类型分开查看：加班/出差/外出/调休）。"""
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")

    if special_type == "compensatory" and not principal.has_permission("leave:read"):
        raise Forbidden("leave:read")

    from app.models.system import Employee

    access = await employee_access(db, principal)
    cond = [
        AttendanceSpecial.employee_id.in_(access.employee_ids()),
        AttendanceSpecial.special_type == special_type,
        AttendanceSpecial.start_date <= end_date,
        AttendanceSpecial.end_date >= start_date,
    ]
    if employee_id is not None:
        cond.append(AttendanceSpecial.employee_id == employee_id)
    if keyword:
        like = f"%{keyword}%"
        cond.append(or_(Employee.name.ilike(like), Employee.employee_no.ilike(like)))

    total = (await db.execute(
        select(func.count(AttendanceSpecial.id))
        .join(Employee, Employee.id == AttendanceSpecial.employee_id)
        .where(*cond)
    )).scalar_one()
    rows = (await db.execute(
        select(AttendanceSpecial, Employee)
        .join(Employee, Employee.id == AttendanceSpecial.employee_id)
        .where(*cond)
        .order_by(AttendanceSpecial.start_date.desc(), Employee.employee_no, AttendanceSpecial.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).all()
    return {"total": total, "items": [{
        "id": s.id,
        "employee_id": s.employee_id,
        "employee_name": e.name,
        "employee_no": e.employee_no,
        "special_type": s.special_type,
        "special_type_label": SPECIAL_TYPE_LABELS.get(s.special_type, s.special_type),
        "start_date": s.start_date.isoformat(),
        "end_date": s.end_date.isoformat(),
        "start_time": _fmt_minute(s.start_minute),
        "end_time": _fmt_minute(s.end_minute),
        "hours": float(s.hours) if s.hours is not None else None,
        "destination": s.destination,
        "reason": s.reason,
        "status": s.status,
    } for s, e in rows]}


@router.get("/attendance/records/{record_id}/detail", response_model=dict)
async def daily_record_detail(
    record_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """考勤日报行详情（用户反馈⑬：每行点开看当天全部明细）。

    聚合：打卡记录 + 请假记录 + 专项记录（加班/出差/外出/调休）+ 日报汇总。
    """
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")

    from app.models.system import Department, Employee

    access = await employee_access(db, principal)
    r = await access.record(db, DailyAttendance, record_id, "考勤记录不存在或无权访问")
    emp = await db.get(Employee, r.employee_id)
    dept = await db.get(Department, emp.department_id) if emp and emp.department_id else None
    shift = await db.get(AttendanceShift, r.shift_id) if r.shift_id else None

    punches = (await db.execute(
        select(PunchRecord).where(
            PunchRecord.employee_id == r.employee_id,
            PunchRecord.work_date == r.work_date,
        ).order_by(PunchRecord.punch_minute)
    )).scalars().all()

    # 夜班详情也要列出次日上半段的请假，日期和时间保留原单据起止。
    shift_warning = None
    try:
        detail_end = max([1440] + [end for _, end in work_intervals(_to_shift(shift))]) if shift else 1440
    except ValueError as exc:
        shift_warning = str(exc)
        detail_end = 2880  # 仅展示历史关联资料，不重新计算或改写旧结果。
    from app.services.daily_basis_visibility import visible_daily_basis
    can_read_leave = principal.has_permission("leave:read")
    leaves = []
    if can_read_leave:
        leaves = (await db.execute(select(LeaveRecord).where(
            LeaveRecord.employee_id == r.employee_id,
            LeaveRecord.start_date <= r.work_date + timedelta(days=detail_end // 1440),
            LeaveRecord.end_date >= r.work_date,
        ))).scalars().all()
        leaves = [lv for lv in leaves
                  if (lv.start_date-r.work_date).days*1440+lv.start_minute < detail_end
                  and (lv.end_date-r.work_date).days*1440+lv.end_minute > 0]
    from app.services.leave_labels import visible_leave_names
    leave_names = await visible_leave_names(db, {lv.leave_type for lv in leaves})

    specials = (await db.execute(
        select(AttendanceSpecial).where(
            AttendanceSpecial.employee_id == r.employee_id,
            AttendanceSpecial.start_date <= r.work_date,
            AttendanceSpecial.end_date >= r.work_date,
            AttendanceSpecial.status == "approved",
            # 旧调休也按请假授权。分组及兼容列表共用同一批可见记录。
            (AttendanceSpecial.special_type != "compensatory") if not can_read_leave else True,
        )
    )).scalars().all()

    from app.services.attendance_freshness import status
    _,pending = await status(db, [r.employee_id], r.work_date, r.work_date)
    paired_makeup_sources = {p.external_id.removesuffix(':out') for p in punches
                             if p.source_system == 'makeup_approval' and p.external_id.endswith(':out')}
    from app.services.payroll_overtime_compensation import verified_compensation_views
    compensation = await verified_compensation_views(db, [r])
    return {
        "record": {
            "needs_recalculation": bool(shift_warning or pending.get((r.employee_id,r.work_date))),
            "recalculation_message": shift_warning or pending.get((r.employee_id,r.work_date)),
            "id": r.id,
            "employee_name": emp.name if emp else None,
            "employee_no": emp.employee_no if emp else None,
            "department_name": dept.name if dept else None,
            "work_date": r.work_date.isoformat(),
            "shift_name": shift.name if shift else None,
            "standard_minutes": r.standard_minutes,
            "actual_minutes": r.actual_minutes,
            **presentation(r),
            "raw_punctuality": display_punctuality(r),
            "outing_minutes": r.outing_minutes,
            "trip_minutes": r.trip_minutes,
            "workday_ot_minutes": r.workday_ot_minutes,
            "restday_ot_minutes": r.restday_ot_minutes,
            "holiday_ot_minutes": r.holiday_ot_minutes,
            "late_minutes": r.late_minutes,
            "early_leave_minutes": r.early_leave_minutes,
            "leave_minutes": r.leave_minutes,
            "is_absent": r.is_absent,
            "is_missing_punch": r.is_missing_punch,
            "exceptions": r.exceptions,
            **visible_daily_basis(r, can_read_leave),
            "overtime_basis": r.overtime_basis,
            "overtime_compensation": compensation.get(r.id),
            "rule_version": r.rule_version,
        },
        "punches": [{
            "id": p.id,
            "punch_type": "上班" if p.punch_type == "punch_in" else "下班",
            "time": (_fmt_relative_minute(p.punch_minute) if p.source_system == "makeup_approval" or p.punch_minute >= 1440
                     or r.day_ownership_basis or r.overtime_basis and r.overtime_basis.get("ownership")
                     else _fmt_minute(p.punch_minute)),
            **({"local_timezone": p.local_timezone, "occurred_at": p.occurred_at}
               if p.occurred_at is not None else {}),
            "source_system": p.source_system,
            "manually_corrected": p.manually_corrected,
            "remark": p.remark,
            "replaced": p.replacement_punch_id is not None,
            "revoked_at": (p.makeup_revocation or {}).get('at'),
            "revoke_reason": (p.makeup_revocation or {}).get('reason'),
            "paired_makeup": p.source_system == 'makeup_approval'
                             and (p.external_id.removesuffix(':out') in paired_makeup_sources),
            "can_revoke": principal.has_permission('attendance:write')
                          and p.source_system == 'makeup_approval' and p.makeup_revocation is None,
        } for p in punches],
        "leaves": [{
            "id": lv.id,
            "leave_type": lv.leave_type,
            "leave_type_label": leave_names[lv.leave_type],
            "start_date": lv.start_date.isoformat(),
            "end_date": lv.end_date.isoformat(),
            "start_time": _fmt_minute(lv.start_minute),
            "end_time": _fmt_minute(lv.end_minute),
            "status": lv.status,
            "reason": lv.reason,
        } for lv in leaves],
        # W13 反馈⑦：不同类型单据分开返回明细（各自字段不同），前端分区展示
        "specials_by_type": {
            "overtime": [{
                "id": sp.id,
                "start_time": (_fmt_relative_minute((sp.start_date-r.work_date).days*1440+sp.start_minute) if r.overtime_basis and r.overtime_basis.get("ownership") else _fmt_minute(sp.start_minute if sp.start_date == r.work_date else 0)),
                "end_time": (_fmt_relative_minute((sp.end_date-r.work_date).days*1440+sp.end_minute) if r.overtime_basis and r.overtime_basis.get("ownership") else _fmt_minute(sp.end_minute if sp.end_date == r.work_date else 1440)),
                "hours": float(sp.hours) if sp.hours is not None else None,
                "reason": sp.reason,
            } for sp in specials if sp.special_type == "overtime"],
            "business_trip": [{
                "id": sp.id,
                "start_date": sp.start_date.isoformat(),
                "end_date": sp.end_date.isoformat(),
                "destination": sp.destination,
                "reason": sp.reason,
            } for sp in specials if sp.special_type == "business_trip"],
            "outing": [{
                "id": sp.id,
                "start_time": (_fmt_relative_minute((sp.start_date-r.work_date).days*1440+sp.start_minute) if r.overtime_basis and r.overtime_basis.get("ownership") else _fmt_minute(sp.start_minute if sp.start_date == r.work_date else 0)),
                "end_time": (_fmt_relative_minute((sp.end_date-r.work_date).days*1440+sp.end_minute) if r.overtime_basis and r.overtime_basis.get("ownership") else _fmt_minute(sp.end_minute if sp.end_date == r.work_date else 1440)),
                "destination": sp.destination,
                "reason": sp.reason,
            } for sp in specials if sp.special_type == "outing"],
            "compensatory": [{
                "id": sp.id,
                "start_date": sp.start_date.isoformat(),
                "end_date": sp.end_date.isoformat(),
                "hours": float(sp.hours) if sp.hours is not None else None,
                "reason": sp.reason,
            } for sp in specials if sp.special_type == "compensatory"],
        },
        # 兼容旧前端：合并列表保留
        "specials": [{
            "id": sp.id,
            "special_type": sp.special_type,
            "special_type_label": SPECIAL_TYPE_LABELS.get(sp.special_type, sp.special_type),
            "hours": float(sp.hours) if sp.hours is not None else None,
            "destination": sp.destination,
            "reason": sp.reason,
        } for sp in specials],
    }


@router.get('/attendance/recalculation-status')
async def recalculation_status(db: DbSession, principal: CurrentPrincipal,
                               start_date: date, end_date: date, employee_id: int | None = None):
    if not principal.has_permission('attendance:read'):
        raise Forbidden('attendance:read')
    if end_date < start_date or (end_date-start_date).days >= 366:
        raise NotFound('请选择不超过366天的有效日期范围')
    access = await employee_access(db, principal)
    from app.models.system import Employee
    from app.services.attendance_freshness import status
    stmt = select(Employee).where(access.predicate())
    if employee_id is not None:
        await access.require_ids(db, [employee_id])
        stmt = stmt.where(Employee.id==employee_id)
    employees = (await db.execute(stmt)).scalars().all()
    _,pending = await status(db,[e.id for e in employees],start_date,end_date)
    names={e.id:e.name for e in employees}
    return {'pending_count':len(pending), 'items':[
        {'employee_id':eid,'employee_name':names[eid],'work_date':str(day),'message':msg}
        for (eid,day),msg in sorted(pending.items())[:100]]}


@router.get('/attendance/overtime-records/{record_id}/source')
async def overtime_source(record_id: int, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('attendance:read'):raise Forbidden('attendance:read')
    access=await employee_access(db,principal)
    row=await access.record(db,AttendanceSpecial,record_id,'加班记录不存在或无权访问')
    if row.special_type!='overtime':raise NotFound()
    from app.models.approval import OvertimeApprovalEffect,FlowInstance
    effect=(await db.execute(select(OvertimeApprovalEffect).where(OvertimeApprovalEffect.special_record_id==row.id))).scalar_one_or_none()
    if effect is None:return {'verified':False,'can_cancel':False,'message':'历史记录尚未核对审批来源，不自动补生效记录或覆盖。'}
    inst=await db.get(FlowInstance,effect.instance_id)
    from app.services.overtime_completion import verify,CompletionError
    try:
        if inst is None or inst.status!='approved':raise CompletionError('原审批状态无法核对')
        verify(effect,row,inst)
    except CompletionError as exc:raise NotFound(str(exc)) from None
    return {'verified':True,'can_cancel':principal.has_permission('attendance:write') and row.status=='approved',
        'instance_id':inst.id,'source_id':effect.source_id,'detail':effect.detail,'end_date':row.end_date.isoformat(),'status':row.status,
        'cancel_reason':effect.cancel_reason,'cancelled_at':effect.cancelled_at.isoformat() if effect.cancelled_at else None,
        'message':'已保存审批来源；有效加班分钟、加班费和调休仍需对应规则计算，不由审批通过直接产生。'}


class CancelOvertimeIn(BaseModel):
    reason: str = Field(min_length=1,max_length=300)


async def _recheck_cancellation_access(request, db, principal, employee_id):
    # 同单双卡写入、来源凭据及期间保护的等待全部完成后，才可复核并提交。
    await db.flush()
    await current_login(request, db, lock=True)
    from app.models.system import Employee
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    access = await employee_access(db, principal)
    await access.require_ids(db, [employee_id])


@router.post('/attendance/punch-records/{record_id}/revoke-makeup')
async def revoke_makeup_punch(record_id: int, payload: CancelOvertimeIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('attendance:write'):
        raise Forbidden('attendance:write')
    reason = payload.reason.strip()
    if not reason:
        raise NotFound('请填写撤销原因')
    from app.services.attendance_freshness import lock_sources
    from app.services.makeup_completion import revoke_makeup, CompletionError
    await lock_sources(db)
    access = await employee_access(db, principal)
    await access.record(db, PunchRecord, record_id, '打卡记录不存在或无权访问')
    row = (await db.execute(select(PunchRecord).where(PunchRecord.id == record_id)
                           .with_for_update().execution_options(populate_existing=True))).scalar_one()
    try:
        repeated = await revoke_makeup(db, row, principal.user_id, reason)
    except CompletionError as exc:
        raise NotFound(str(exc)) from None
    await _recheck_cancellation_access(request, db, principal, row.employee_id)
    await db.commit()
    return {'id': row.id, 'idempotent': repeated, 'message': '补卡已撤销，请重算受影响的考勤。'}


@router.post('/attendance/overtime-records/{record_id}/cancel')
async def cancel_overtime(record_id: int, payload: CancelOvertimeIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('attendance:write'):raise Forbidden('attendance:write')
    if not payload.reason.strip():raise NotFound('请填写取消原因')
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    access=await employee_access(db,principal)
    await access.record(db,AttendanceSpecial,record_id,'加班记录不存在或无权访问')
    row=(await db.execute(select(AttendanceSpecial).where(AttendanceSpecial.id==record_id).with_for_update().execution_options(populate_existing=True))).scalar_one()
    if row.special_type!='overtime':raise NotFound()
    from app.services.overtime_completion import cancel,CompletionError
    try:repeated=await cancel(db,row,principal.user_id,payload.reason.strip())
    except CompletionError as exc:raise NotFound(str(exc)) from None
    await _recheck_cancellation_access(request, db, principal, row.employee_id)
    await db.commit()
    return {'id':row.id,'idempotent':repeated,'message':'加班记录已取消，原审批和取消原因保留；请核对受影响考勤。'}


@router.get('/attendance/public-outing-records/{record_id}/source')
async def public_outing_source(record_id:int,db:DbSession,principal:CurrentPrincipal):
    if not principal.has_permission('attendance:read'):raise Forbidden('attendance:read')
    access=await employee_access(db,principal)
    row=await access.record(db,AttendanceSpecial,record_id,'公出记录不存在或无权访问')
    if row is None or row.special_type not in ('outing','business_trip'):raise NotFound()
    from app.services.public_outing_completion import view,CompletionError
    try:return await view(db,row,principal.has_permission('attendance:write'))
    except CompletionError as exc:raise NotFound(str(exc)) from None


@router.post('/attendance/public-outing-records/{record_id}/cancel')
async def cancel_public_outing(record_id:int,payload:CancelOvertimeIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    if not principal.has_permission('attendance:write'):raise Forbidden('attendance:write')
    reason=payload.reason.strip()
    if not reason:raise NotFound('请填写取消公出的原因')
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    access=await employee_access(db,principal)
    await access.record(db,AttendanceSpecial,record_id,'公出记录不存在或无权访问')
    row=await db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.id==record_id).with_for_update().execution_options(populate_existing=True))
    if row is None or row.special_type not in ('outing','business_trip'):raise NotFound()
    from app.services.public_outing_completion import cancel,CompletionError
    try:repeated=await cancel(db,row,principal.user_id,reason)
    except CompletionError as exc:raise NotFound(str(exc)) from None
    await _recheck_cancellation_access(request, db, principal, row.employee_id)
    await db.commit()
    return dict(id=row.id,idempotent=repeated,message='已取消外出或出差记录，原审批和取消原因已保留。请核对并重算相关日期的考勤。')
