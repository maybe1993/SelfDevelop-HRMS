"""W10 制造业考勤 API：排班计划 / 节假日 / 请假 / 重算升级（P7）。

此前考勤只有"单一默认班次套所有人"，完全没有国内制造业场景：
- 倒班（两班/三班倒、做一休一、做六休一）→ shift_schedule 排班计划
- 法定节假日与调休补班 → holiday_calendar（当天性质由表决定，不再看周末）
- 请假扣薪与"请假不算旷工" → leave_record，重算时联动

重算逻辑（/attendance/calculate）升级：
1. 日类型判定：holiday_calendar 优先 → 排班班次 → 周末
2. 每人每天用自己的排班班次与容忍参数（不再全员一个班次）
3. 已批准请假折算 leave_minutes，请假当天无打卡不算旷工
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from fastapi import APIRouter, Query, Request
from app.services.leave_labels import LEAVE_TYPES, visible_leave_names
from app.services.overtime_engine import validate_pay_mode
from pydantic import BaseModel, Field, StrictInt, field_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.employment_dates import employment_day
from app.core.login_access import current_login
from app.services.settings_access import require_settings_access, validate_settings_people, visible_settings
from app.services.permissions import OVERTIME_RULE_MANAGE
from app.services.employee_access import employee_access
from app.services.secondment import attendance_date_scope, require_attendance_dates
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.api.scheduling import _split_by_break, _to_shift, ShiftCreate
from app.models.attendance import (
    AttendanceMonthSummary,
    AttendanceShift,
    DailyAttendance,
    HolidayCalendar,
    LeaveQuota,
    LeaveRecord,
    LeaveType,
    OvertimeRule,
    PunchRecord,
    ShiftSchedule,
)
from app.services.attendance_calc import (
    PunchRow,
    build_punches_by_employee,
    days_in_range,
    summarize_day,
)
from app.services.attendance_rules import PunchRule, Shift, DAY_TYPE_HOLIDAY, DAY_TYPE_REST, DAY_TYPE_WORK

router = APIRouter(prefix="/api/v1", tags=["attendance-schedule"])


async def _recheck_schedule_access(request, db, principal, employee_ids=(), *, spans=None):
    # 所有业务 SQL 等待结束后再锁登录；失效时同一请求的修改整体撤回。
    await db.flush()
    await current_login(request, db, lock=True)
    from app.models.system import Employee
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    access = await employee_access(db, principal)
    if spans is None:
        await access.require_ids(db, employee_ids)
    else:
        await require_attendance_dates(db, access, spans)

# ---------- 排班计划 ----------
from app.services.schedule_assignments import AssignItem


class AssignRequest(BaseModel):
    items: list[AssignItem] = Field(min_length=1, max_length=1000)


class GroupDefaultsIn(BaseModel):
    employee_ids: list[StrictInt] = Field(min_length=1, max_length=200)
    start_date: date
    end_date: date

    @field_validator('employee_ids')
    @classmethod
    def unique_employees(cls, ids):
        if any(employee_id <= 0 for employee_id in ids) or len(ids) != len(set(ids)):
            raise ValueError('请选择有效且不重复的员工')
        return ids


class GroupDefaultsConfirmIn(GroupDefaultsIn):
    expected_digest: str = Field(pattern=r'^[a-f0-9]{64}$')


class CycleRequest(BaseModel):
    """循环排班（倒班）：从 anchor 起按 pattern 周期填充到 end_date。"""

    employee_ids: list[int] = Field(min_length=1, max_length=200)
    anchor_date: date
    end_date: date
    # 周期内每天的班次 id；None 表示休息（不排班）
    pattern: list[int | None] = Field(min_length=1, max_length=31)


@router.get("/attendance/schedule")
async def list_schedule(
    db: DbSession,
    principal: CurrentPrincipal,
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: int | None = Query(default=None),
) -> dict:
    """排班计划查询（按日期区间）。"""
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")
    if end_date < start_date:
        raise NotFound("结束日期不能早于开始日期")
    access = await employee_access(db, principal)
    conds = [attendance_date_scope(access, ShiftSchedule.employee_id, ShiftSchedule.work_date),
             ShiftSchedule.work_date >= start_date, ShiftSchedule.work_date <= end_date]
    if employee_id is not None:
        conds.append(ShiftSchedule.employee_id == employee_id)
    rows = (await db.execute(
        select(ShiftSchedule).where(*conds).order_by(ShiftSchedule.work_date)
    )).scalars().all()
    shift_rows = (await db.execute(select(AttendanceShift))).scalars().all()
    shift_map = {s.id: s for s in shift_rows}
    from app.models.system import Employee
    people = dict((await db.execute(select(Employee.id, Employee.name)
                  .where(Employee.id.in_({row.employee_id for row in rows})))).all()) if rows else {}
    borrowed = []
    if not access.unrestricted and access.departments:
        from app.models.secondment import EmployeeSecondment
        borrowed = [dict(person) for person in (await db.execute(select(Employee.id, Employee.employee_no, Employee.name)
            .where(Employee.id.in_(select(EmployeeSecondment.employee_id).where(
                EmployeeSecondment.host_department_id.in_(access.departments), EmployeeSecondment.cancelled_at.is_(None),
                EmployeeSecondment.start_date <= end_date, EmployeeSecondment.end_date >= start_date)))
            .order_by(Employee.employee_no))).mappings()]
    from app.services.schedule_changes import active_versions, matching_version
    versions = await active_versions(db, start_date, end_date) if rows else []
    return {
        "borrowed_employees": borrowed,
        "items": [{
            "employee_id": r.employee_id,
            "employee_name": people.get(r.employee_id),
            "work_date": r.work_date.isoformat(),
            "shift_id": r.shift_id,
            "shift_code": shift_map[r.shift_id].code if r.shift_id in shift_map else None,
            "shift_name": shift_map[r.shift_id].name if r.shift_id in shift_map else None,
            "source": r.source,
            "schedule_change_approval_required": matching_version(versions, r.employee_id, r.work_date) is not None,
        } for r in rows],
    }


@router.get('/attendance/schedule/export')
async def export_schedule(request: Request, db: DbSession, principal: CurrentPrincipal,
                          month: str = Query(pattern=r'^\d{4}-\d{2}$')):
    from calendar import monthrange
    from fastapi.responses import Response
    from starlette.concurrency import run_in_threadpool
    from app.api.auth import ApiError
    from app.core.logging import get_logger
    from app.models.system import Employee
    from app.services.text_workbook import make_text_workbook

    for permission in ('attendance:read', 'attendance:schedule_export'):
        if not principal.has_permission(permission):
            raise Forbidden(permission, '请联系管理员开通查看考勤和导出员工排班权限。')
    try:
        start = date.fromisoformat(month + '-01')
        finish = start.replace(day=monthrange(start.year, start.month)[1])
    except ValueError:
        raise ApiError('INVALID_PERIOD', '请选择有效的排班月份。', 422) from None

    async def visible_rows():
        access = await employee_access(db, principal)
        query = (select(Employee.employee_no, Employee.name, ShiftSchedule.work_date, AttendanceShift.name)
                 .select_from(ShiftSchedule).join(Employee, Employee.id == ShiftSchedule.employee_id)
                 .join(AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id)
                 .where(ShiftSchedule.work_date.between(start, finish),
                        attendance_date_scope(access, ShiftSchedule.employee_id, ShiftSchedule.work_date))
                 .order_by(ShiftSchedule.work_date, Employee.employee_no, ShiftSchedule.id))
        return (await db.execute(query)).all()

    rows = await visible_rows()
    content = await run_in_threadpool(make_text_workbook, '员工排班', ['工号', '姓名', '排班日期', '已生效班次'], rows)
    await current_login(request, db, lock=True)
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    if rows != await visible_rows():
        raise ApiError('SCHEDULE_EXPORT_CHANGED', '排班或负责的员工范围已经变化，请刷新后再导出。', 409)
    get_logger('hrms.schedule').info('导出员工排班', extra={'user_id': principal.user_id,
        'context': {'month': month, 'row_count': len(rows)}})
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="schedule-{start:%Y-%m}.xlsx"',
                             'Cache-Control': 'private, no-store'})


@router.post("/attendance/schedule/assign")
async def assign_schedule(
    payload: AssignRequest, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """手工排班（覆盖写：同员工同日期以新班次为准）。冲突班次校验。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    spans = [(item.employee_id, item.work_date, item.work_date) for item in payload.items]
    await require_attendance_dates(db, await employee_access(db, principal), spans)

    from app.services.schedule_assignments import save_assignments
    from app.services.schedule_hours_limit import save_notice
    warnings, period_warnings = await save_assignments(db, payload.items)
    await _recheck_schedule_access(request, db, principal, spans=spans)
    await db.commit()
    return {"count": len(payload.items), "message": f"已保存 {len(payload.items)} 条排班" + save_notice(warnings, period_warnings), "weekly_warnings":warnings, "period_warnings":period_warnings}


async def _authorize_group_defaults(payload, db, principal):
    from app.api.auth import ApiError

    if payload.end_date < payload.start_date:
        raise ApiError('SCHEDULE_GROUP_RANGE', '结束日期不能早于开始日期', 422)
    if len(payload.employee_ids) * ((payload.end_date - payload.start_date).days + 1) > 1000:
        raise ApiError('SCHEDULE_GROUP_RANGE', '一次最多核对 1000 个员工日期，请缩短区间或减少员工', 422)
    spans = [(employee_id, payload.start_date, payload.end_date) for employee_id in payload.employee_ids]
    await require_attendance_dates(db, await employee_access(db, principal), spans)
    return spans


async def _group_defaults_preview(payload, db, principal):
    from app.api.auth import ApiError
    from app.services.schedule_group_defaults import preview

    try:
        return await preview(db, principal, payload.employee_ids, payload.start_date, payload.end_date)
    except ValueError as exc:
        raise ApiError('SCHEDULE_GROUP_REVIEW', str(exc), 409) from None


@router.post("/attendance/schedule/group-defaults/preview")
async def preview_group_defaults(payload: GroupDefaultsIn, db: DbSession, principal: CurrentPrincipal) -> dict:
    if not principal.has_permission('attendance:write'):
        raise Forbidden('attendance:write')
    await _authorize_group_defaults(payload, db, principal)
    result, _ = await _group_defaults_preview(payload, db, principal)
    return result


@router.post("/attendance/schedule/group-defaults/confirm")
async def confirm_group_defaults(payload: GroupDefaultsConfirmIn, request: Request,
                                 db: DbSession, principal: CurrentPrincipal) -> dict:
    from app.api.auth import ApiError
    from app.services.attendance_freshness import lock_employees, lock_sources
    from app.services.schedule_assignments import save_assignments
    from app.services.schedule_hours_limit import save_notice

    if not principal.has_permission('attendance:write'):
        raise Forbidden('attendance:write')
    spans = await _authorize_group_defaults(payload, db, principal)
    await lock_sources(db)
    await lock_employees(db, payload.employee_ids)
    await require_attendance_dates(db, await employee_access(db, principal), spans)
    result, items = await _group_defaults_preview(payload, db, principal)
    if result['digest'] != payload.expected_digest:
        raise ApiError('SCHEDULE_GROUP_CHANGED', '分组、班次或日期状态已变化，请重新核对后再保存', 409)
    if not result['can_confirm']:
        raise ApiError('SCHEDULE_GROUP_REVIEW', '请先处理预览中待核对的员工，并至少选择一个可补排的日期', 409)
    warnings, period_warnings = await save_assignments(db, items)
    await _recheck_schedule_access(request, db, principal, spans=spans)
    await db.commit()
    return {"count": len(items), "message": f"已补排 {len(items)} 条班次" + save_notice(warnings, period_warnings),
            "weekly_warnings": warnings, "period_warnings": period_warnings}


@router.post("/attendance/schedule/cycle")
async def cycle_schedule(
    payload: CycleRequest, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """倒班循环排班：如「做一休一」pattern=[早班,null]；「做六休一」pattern=[早×6,null]。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    if payload.end_date < payload.anchor_date:
        raise NotFound("结束日期不能早于起始日")
    if (payload.end_date - payload.anchor_date).days > 370:
        raise NotFound("单次循环排班最长 370 天，请分段排")

    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    spans = [(employee_id, payload.anchor_date, payload.end_date) for employee_id in payload.employee_ids]
    await require_attendance_dates(db, await employee_access(db, principal), spans)
    from app.services.attendance_locks import protect
    await protect(db, payload.employee_ids, payload.anchor_date, payload.end_date, neighbors=True)
    shift_ids = {s for s in payload.pattern if s is not None}
    shifts = (await db.execute(
        select(AttendanceShift).where(AttendanceShift.id.in_(shift_ids or {-1}))
    )).scalars().all()
    if len(shifts) != len(shift_ids):
        raise NotFound("pattern 里存在无效的班次 id")

    from app.services.shift_definition import require_assignable
    try:
        require_assignable(shifts)
    except ValueError as exc:
        raise NotFound(str(exc))

    pattern_len = len(payload.pattern)
    changes = {}
    for emp_id in payload.employee_ids:
        for offset in range((payload.end_date - payload.anchor_date).days + 1):
            shift_id = payload.pattern[offset % pattern_len]
            if shift_id is not None:
                changes[(emp_id, payload.anchor_date + timedelta(days=offset))] = shift_id
    from app.services.schedule_changes import guard_direct_changes
    unchanged = await guard_direct_changes(db, changes)
    count = len(changes)
    from app.services.employment_cutoffs import require_schedule_dates
    try:
        await require_schedule_dates(db, changes)
    except ValueError as exc:
        from app.api.auth import ApiError
        raise ApiError('SCHEDULE_EMPLOYMENT_DATES', str(exc), status=409) from None
    from app.services.schedule_edit_window import check as check_edit_window
    await check_edit_window(db, changes)
    from app.services.schedule_overlap import check
    await check(db, changes)
    from app.services.schedule_calendar import check as check_calendar
    await check_calendar(db, changes)
    from app.services.schedule_hours_limit import check_proposed, save_notice
    warnings, period_warnings = await check_proposed(db, changes)
    for (emp_id, day), shift_id in changes.items():
        if (emp_id, day) in unchanged:
            continue
        stmt = pg_insert(ShiftSchedule).values(employee_id=emp_id, work_date=day,
                                              shift_id=shift_id, source="cycle")
        await db.execute(stmt.on_conflict_do_update(
            index_elements=["employee_id", "work_date"],
            set_={"shift_id": stmt.excluded.shift_id, "source": "cycle", "updated_at": func.now()}))
    await _recheck_schedule_access(request, db, principal, spans=spans)
    await db.commit()
    return {"count": count, "message": f"循环排班完成，共生成 {count} 条排班" + save_notice(warnings, period_warnings), "weekly_warnings":warnings, "period_warnings":period_warnings}


@router.delete("/attendance/schedule")
async def clear_schedule(
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: int | None = Query(default=None),
) -> dict:
    """清空区间排班（重排前清理）。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    if end_date < start_date:
        raise NotFound('结束日期不能早于开始日期。')
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    conds = [ShiftSchedule.work_date >= start_date, ShiftSchedule.work_date <= end_date]
    if employee_id is not None:
        conds.append(ShiftSchedule.employee_id == employee_id)
    access = await employee_access(db, principal)
    target_rows = (await db.scalars(select(ShiftSchedule).where(*conds))).all()
    targets = [r.employee_id for r in target_rows]
    spans = ([(employee_id, start_date, end_date)] if employee_id is not None else
             [(row.employee_id, row.work_date, row.work_date) for row in target_rows])
    await require_attendance_dates(db, access, spans)
    from app.services.attendance_locks import protect
    await protect(db, targets, start_date, end_date, neighbors=True)
    from app.services.schedule_edit_window import check as check_edit_window
    await check_edit_window(db, [(r.employee_id, r.work_date) for r in target_rows])
    from app.services.schedule_calendar import check as check_calendar
    changes = {(r.employee_id, r.work_date): None for r in target_rows}
    await check_calendar(db, changes)
    from app.services.schedule_changes import guard_direct_changes
    await guard_direct_changes(db, changes)
    from app.services.schedule_hours_limit import check_proposed, save_notice
    warnings, period_warnings = await check_proposed(db, changes)
    result = await db.execute(delete(ShiftSchedule).where(*conds))
    await _recheck_schedule_access(request, db, principal, spans=spans)
    await db.commit()
    return {"deleted": result.rowcount or 0, "message": f"已清除 {result.rowcount or 0} 条排班" + save_notice(warnings, period_warnings), "weekly_warnings":warnings, "period_warnings":period_warnings}


# ---------- 节假日 ----------
class HolidayItem(BaseModel):
    holiday_date: date
    kind: str = Field(pattern="^(holiday|workday)$")
    name: str | None = Field(default=None, max_length=64)
    year: int | None = None


class HolidayBulkRequest(BaseModel):
    items: list[HolidayItem] = Field(min_length=1, max_length=400)


@router.get("/attendance/holidays")
async def list_holidays(
    db: DbSession, principal: CurrentPrincipal,
    year: int = Query(...),
) -> list[dict]:
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")
    rows = (await db.execute(
        select(HolidayCalendar).where(HolidayCalendar.year == year)
        .order_by(HolidayCalendar.holiday_date)
    )).scalars().all()
    return [{
        "id": r.id, "holiday_date": r.holiday_date.isoformat(),
        "kind": r.kind, "name": r.name, "year": r.year,
    } for r in rows]


@router.post("/attendance/holidays")
async def upsert_holidays(
    payload: HolidayBulkRequest, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """批量维护节假日/调休（覆盖写）。kind=holiday 假日 / workday 调休补班。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    from app.services.attendance_locks import protect, active
    locked_ids = {eid for row, _ in await active(db) for eid in row.employee_ids}
    for item in payload.items:
        await protect(db, locked_ids, item.holiday_date, item.holiday_date, neighbors=True)
        year = item.year or item.holiday_date.year
        stmt = pg_insert(HolidayCalendar).values(
            holiday_date=item.holiday_date, kind=item.kind,
            name=item.name, year=year,
        ).on_conflict_do_update(
            index_elements=["holiday_date"],
            set_={"kind": pg_insert(HolidayCalendar).excluded.kind,
                  "name": pg_insert(HolidayCalendar).excluded.name,
                  "year": pg_insert(HolidayCalendar).excluded.year},
        )
        await db.execute(stmt)
    await _recheck_schedule_access(request, db, principal, [])
    await db.commit()
    return {"count": len(payload.items), "message": f"已保存 {len(payload.items)} 条节假日/调休"}


# ---------- 请假 ----------
from uuid import UUID


class LeaveItem(BaseModel):
    proof_id: UUID | None = None
    employee_id: int
    leave_type: str = Field(min_length=1, max_length=24, pattern="^[a-z][a-z0-9_]*$")
    calculate_from_times: bool = False
    start_date: date
    end_date: date
    # 半天假：上午 0-720 / 下午 720-1440；全天 0-1440
    start_minute: int = Field(default=0, ge=0, le=1440)
    end_minute: int = Field(default=1440, ge=0, le=1440)
    leave_days: float = Field(default=1.0, ge=0.5, le=366)
    reason: str | None = Field(default=None, max_length=500)


@router.get("/attendance/leaves/options")
async def manual_leave_options(employee_id: int, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")
    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    from app.services.personal_leave_types import available_types
    kinds, _ = await available_types(db, employee_id)
    can_upload = principal.has_permission('attendance:leave_proof_read')
    return {"items": [{"key": kind.key, "name": kind.name,
                       **({"require_proof": True} if kind.require_proof else {})}
                      for kind in kinds if can_upload or not kind.require_proof]}


@router.get("/attendance/leaves")
async def list_leaves(
    db: DbSession,
    principal: CurrentPrincipal,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    employee_id: int | None = Query(default=None),
    status: str | None = Query(default=None, pattern="^(pending|approved|rejected|cancelled)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    if not principal.has_permission("leave:read"):
        raise Forbidden("leave:read")
    access = await employee_access(db, principal)
    conds = [LeaveRecord.employee_id.in_(access.employee_ids())]
    if start_date is not None:
        conds.append(LeaveRecord.end_date >= start_date)
    if end_date is not None:
        conds.append(LeaveRecord.start_date <= end_date)
    if employee_id is not None:
        conds.append(LeaveRecord.employee_id == employee_id)
    if status:
        conds.append(LeaveRecord.status == status)
    stmt = select(LeaveRecord)
    count_stmt = select(func.count(LeaveRecord.id))
    if conds:
        stmt = stmt.where(*conds)
        count_stmt = count_stmt.where(*conds)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (await db.execute(
        stmt.order_by(LeaveRecord.start_date.desc(), LeaveRecord.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    emp_ids = {r.employee_id for r in rows}
    from app.api.leave_actions import allowed_actions
    name_map: dict[int, str] = {}
    if emp_ids:
        from app.models.system import Employee
        for e in (await db.execute(
            select(Employee).where(Employee.id.in_(emp_ids))
        )).scalars().all():
            name_map[e.id] = e.name
    from app.services.leave_proofs import visible_record_proofs
    proofs = await visible_record_proofs(db, principal, rows) if rows else {}
    leave_names = await visible_leave_names(db, {r.leave_type for r in rows})
    return {
        "total": total,
        "items": [{
            "id": r.id, "employee_id": r.employee_id,
            "employee_name": name_map.get(r.employee_id),
            "leave_type": r.leave_type,
            "proof": proofs.get(r.id),
            "leave_type_label": leave_names[r.leave_type],
            "start_date": r.start_date.isoformat(), "end_date": r.end_date.isoformat(),
            "start_minute": r.start_minute, "end_minute": r.end_minute,
            "leave_days": float(r.leave_days), "reason": r.reason,
            "status": r.status,
            "allowed_actions": allowed_actions(r, principal.has_permission("leave:write")),
            "requires_new_request": r.approval_instance_id is not None and r.status != 'approved',
        } for r in rows],
    }


@router.post("/attendance/leaves", status_code=201)
async def create_leave(
    payload: LeaveItem, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """HR 代录请假（默认 approved 生效；pending 不参与考勤计算）。"""
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")
    if payload.end_date < payload.start_date:
        raise NotFound("结束日期不能早于开始日期")
    if (payload.end_date == payload.start_date and payload.end_minute <= payload.start_minute):
        raise NotFound("请假时段无效：结束时间必须晚于开始时间")
    access = await employee_access(db, principal)
    employee = await access.employee(db, payload.employee_id)

    # W12 用户反馈⑪：按假期类型的规则校验
    lt = (await db.execute(
        select(LeaveType).where(LeaveType.key == payload.leave_type)
    )).scalar_one_or_none()
    if lt is None:
        raise NotFound("找不到所选假别，请刷新列表后重选。")
    if lt.status != "active":
        raise NotFound(f"假期类型「{lt.name}」已停用，不能新增请假")
    if lt.is_public_rest:
        raise NotFound(f"「{lt.name}」是公休假类（随排班休息日），不需要也不应该提交请假单")
    if not payload.calculate_from_times and lt.max_continuous_days and payload.leave_days > float(lt.max_continuous_days):
        raise NotFound(
            f"「{lt.name}」单次连续请假不能超过 {float(lt.max_continuous_days):g} 天，"
            f"本次申请 {float(payload.leave_days):g} 天"
        )
    if lt.advance_notice_days > 0 and payload.start_date < date.today() + timedelta(
        days=lt.advance_notice_days
    ):
        raise NotFound(
            f"「{lt.name}」需至少提前 {lt.advance_notice_days} 天申请"
        )

    # W14 反馈④：额度占用校验（有额度账本时按剩余额度拦截）
    # 有额度的代录由统一凭据服务核对可用额及审批中预占。

    from decimal import Decimal
    row = LeaveRecord(
        employee_id=payload.employee_id, leave_type=payload.leave_type,
        start_date=payload.start_date, end_date=payload.end_date,
        start_minute=payload.start_minute, end_minute=payload.end_minute,
        leave_days=Decimal(str(payload.leave_days)),
        reason=payload.reason, status="approved",
    )
    from app.api.leave_actions import apply_leave_usage
    if payload.proof_id and not principal.has_permission('attendance:leave_proof_read'):
        raise Forbidden('attendance:leave_proof_read')
    await apply_leave_usage(db, "record_manual", row, payload.calculate_from_times, payload.proof_id)
    db.add(row)
    await db.flush()
    from app.services.attendance_freshness import leave_changed
    await leave_changed(db, row)
    await _recheck_schedule_access(request, db, principal, [payload.employee_id])
    message = f"已录入{employee.name}的{lt.name}记录"
    await db.commit()
    return {"id": row.id, "message": message}


@router.patch("/attendance/leaves/{leave_id}")
async def update_leave_status(
    leave_id: int,
    payload: dict,
    request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """审批/撤销请假。approved 生效参与考勤；cancelled/rejected 不参与。"""
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")
    access = await employee_access(db, principal)
    row = await access.record(db, LeaveRecord, leave_id, "请假记录不存在或无权访问")
    employee_ids = [row.employee_id]
    status = payload.get("status")
    if status not in ("approved", "rejected", "cancelled"):
        raise NotFound("状态只允许 approved/rejected/cancelled")
    from app.api.leave_actions import apply_leave_usage
    await apply_leave_usage(db, 'lock_employee', row.employee_id)
    await db.refresh(row)
    was_approved = row.status == 'approved'
    if status == 'approved' and row.status != 'approved':
        if row.approval_instance_id is not None:
            raise NotFound('审批生成的请假撤销后，请重新发起申请，不能直接恢复')
        await apply_leave_usage(db, 'record_manual', row)
    elif status != 'approved':
        await apply_leave_usage(db, 'release_record', row)
    row.status = status
    if was_approved != (status == 'approved'):
        from app.services.attendance_freshness import leave_changed
        await leave_changed(db, row)
    await _recheck_schedule_access(request, db, principal, employee_ids)
    await db.commit()
    return {"id": row.id, "status": row.status, "message": "请假状态已更新；如已计算考勤，请重新计算"}


# ---------- W11：假期类型配置（用户反馈⑨ 假期灵活设置） ----------

from app.services import leave_balance_settings


class LeaveTypeCreate(BaseModel):
    comp_expiry_mode: str | None = Field(default=None, pattern="^(rolling_months|period_end|year_end|designated_month)$")
    comp_expiry_month: int | None = Field(default=None, ge=1, le=12)
    comp_expiry_anchor_year: int | None = Field(default=None, ge=1900, le=9997)
    balance_unit: str | None = Field(default=None, pattern="^(hour|day)$")
    balance_step: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=6)
    allow_overdraft: bool = False
    overdraft_limit: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=6)
    key: str = Field(min_length=1, max_length=24, pattern="^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=32)
    paid: bool = False
    unit: str = Field(default="day", pattern="^(day|hour)$")
    annual_quota: float | None = Field(default=None, ge=0, le=366)
    quota_mode: str = Field(default="none", pattern="^(none|annual|onboard)$")
    allow_half_day: bool = True
    # W12 假期规则（用户反馈⑪）
    gender_limit: str = Field(default="none", pattern="^(none|male|female)$")
    min_unit: str = Field(default="day", pattern="^(day|half|hour)$")
    max_continuous_days: float = Field(default=0, ge=0, le=366,
                                       description="单次连续上限，0=不限")
    advance_notice_days: int = Field(default=0, ge=0, le=90,
                                     description="需提前申请天数，0=不限制")
    require_proof: bool = False
    # W13 反馈③④⑤⑥：额度计算方式 / 调休 / 公休
    quota_calc_mode: str = Field(default="none", pattern="^(none|fixed|tenure)$",
                                 description="none无额度/fixed固定额度/tenure按司龄计算")
    annual_tenure_rules: list[dict] | None = Field(
        default=None, max_length=20,
        description='司龄分档 [{"years":1,"days":5},...]，tenure 模式使用',
    )
    special_kind: str = Field(default="normal", pattern="^(normal|compensatory)$",
                              description="normal普通/compensatory调休（额度来自加班）")
    ot_type_scope: str | None = Field(default=None, pattern="^(all|workday|restday|holiday)$",
                                      description="调休可抵扣的加班类型")
    ot_to_leave_ratio: float = Field(default=1.0, ge=0.1, le=10,
                                     description="加班时长→调休时长比例")
    expiry_months: int = Field(default=0, ge=0, le=120,
                               description="额度有效期（月），0=不过期")
    is_public_rest: bool = Field(default=False,
                                 description="公休：额度随排班休息日，不参与请假扣薪")
    remark: str | None = Field(default=None, max_length=200)


@router.get("/attendance/leave-types", response_model=list[dict])
async def list_leave_types(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")
    rows = (
        await db.execute(select(LeaveType).order_by(LeaveType.id))
    ).scalars().all()
    return [
        {
            "id": r.id, "key": r.key, "name": r.name, "paid": r.paid,
            "unit": r.unit, **leave_balance_settings.settings(r),
            "annual_quota": str(r.annual_quota) if r.annual_quota is not None else None,
            "quota_mode": r.quota_mode, "allow_half_day": r.allow_half_day,
            "gender_limit": r.gender_limit,
            "min_unit": r.min_unit,
            "max_continuous_days": float(r.max_continuous_days or 0),
            "advance_notice_days": r.advance_notice_days,
            "require_proof": r.require_proof,
            "quota_calc_mode": r.quota_calc_mode or "none",
            "annual_tenure_rules": (
                json.loads(r.annual_tenure_rules) if r.annual_tenure_rules else None
            ),
            "special_kind": r.special_kind or "normal",
            "ot_type_scope": r.ot_type_scope,
            "ot_to_leave_ratio": float(r.ot_to_leave_ratio or 1),
            "expiry_months": r.expiry_months or 0,
            "comp_expiry_mode": r.comp_expiry_mode or "rolling_months",
            "comp_expiry_month": r.comp_expiry_month,
            "comp_expiry_anchor_year": r.comp_expiry_anchor_year,
            "is_public_rest": bool(r.is_public_rest),
            "remark": r.remark, "status": r.status,
        }
        for r in rows
    ]


@router.post("/attendance/leave-types", status_code=201, response_model=dict)
async def create_leave_type(
    payload: LeaveTypeCreate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    from app.services.exempt_execution import protect_catalog as protect_source
    try:await protect_source(db)
    except ValueError as exc:raise NotFound(str(exc)) from None
    if payload.special_kind == 'compensatory':
        from app.services.comp_credit import ensure_new_comp_type
        await ensure_new_comp_type(db, payload.is_public_rest)
    exists = (
        await db.execute(select(LeaveType).where(LeaveType.key == payload.key))
    ).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"假期编码「{payload.key}」已存在")
    row = LeaveType(
        key=payload.key, name=payload.name, paid=payload.paid, unit=payload.unit,
        annual_quota=Decimal(str(payload.annual_quota)) if payload.annual_quota is not None else None,
        quota_mode=payload.quota_mode, allow_half_day=payload.allow_half_day,
        gender_limit=payload.gender_limit, min_unit=payload.min_unit,
        max_continuous_days=Decimal(str(payload.max_continuous_days)),
        advance_notice_days=payload.advance_notice_days,
        require_proof=payload.require_proof,
        quota_calc_mode=payload.quota_calc_mode,
        annual_tenure_rules=(
            json.dumps(payload.annual_tenure_rules, ensure_ascii=False)
            if payload.annual_tenure_rules else None
        ),
        special_kind=payload.special_kind,
        ot_type_scope=payload.ot_type_scope if payload.special_kind == "compensatory" else None,
        ot_to_leave_ratio=Decimal(str(payload.ot_to_leave_ratio)),
        expiry_months=payload.expiry_months,
        is_public_rest=payload.is_public_rest,
        remark=payload.remark,
    )
    try:
        leave_balance_settings.apply_settings(row, payload)
    except ValueError as exc:
        raise NotFound(str(exc)) from None
    db.add(row)
    await _recheck_schedule_access(request, db, principal, [])
    await db.commit()
    return {"id": row.id, "message": f"假期类型「{row.name}」已创建。"}


@router.put("/attendance/leave-types/{type_id}", response_model=dict)
async def update_leave_type(
    type_id: int, payload: LeaveTypeCreate, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """修改假期类型（名称/计薪/额度/单位/规则等）。编码不可改（被请假记录引用）。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(LeaveType, type_id)
    if row is None:
        raise NotFound("假期类型不存在")
    if row.special_kind == 'compensatory' and (payload.special_kind != 'compensatory' or payload.is_public_rest):
        from app.models.comp_credit import OvertimeLeaveCredit
        if await db.scalar(select(OvertimeLeaveCredit.id).join(LeaveQuota)
                           .where(LeaveQuota.leave_type == row.key).limit(1)):
            raise NotFound('这个调休假别已有转入记录。请保留假别类型，避免影响原余额和截止日期。')
    if row.status == 'active' and payload.special_kind == 'compensatory' and row.special_kind != 'compensatory':
        from app.services.comp_credit import ensure_new_comp_type
        await ensure_new_comp_type(db, payload.is_public_rest)
    if row.status=='active' and row.name!=payload.name:
        from app.services.exempt_execution import protect_catalog as protect_source
        try:await protect_source(db)
        except ValueError as exc:raise NotFound(str(exc)) from None
    if row.key != payload.key:
        other = (
            await db.execute(select(LeaveType).where(LeaveType.key == payload.key))
        ).scalar_one_or_none()
        if other is not None:
            raise NotFound(f"假期编码「{payload.key}」已被「{other.name}」使用")

    row.name = payload.name
    row.paid = payload.paid
    row.unit = payload.unit
    row.annual_quota = (
        Decimal(str(payload.annual_quota)) if payload.annual_quota is not None else None
    )
    row.quota_mode = payload.quota_mode
    row.allow_half_day = payload.allow_half_day
    row.gender_limit = payload.gender_limit
    row.min_unit = payload.min_unit
    row.max_continuous_days = Decimal(str(payload.max_continuous_days))
    row.advance_notice_days = payload.advance_notice_days
    row.require_proof = payload.require_proof
    row.quota_calc_mode = payload.quota_calc_mode
    row.annual_tenure_rules = (
        json.dumps(payload.annual_tenure_rules, ensure_ascii=False)
        if payload.annual_tenure_rules else None
    )
    row.special_kind = payload.special_kind
    row.ot_type_scope = payload.ot_type_scope if payload.special_kind == "compensatory" else None
    row.ot_to_leave_ratio = Decimal(str(payload.ot_to_leave_ratio))
    row.expiry_months = payload.expiry_months
    try:
        leave_balance_settings.apply_settings(row, payload)
    except ValueError as exc:
        raise NotFound(str(exc)) from None
    row.is_public_rest = payload.is_public_rest
    row.remark = payload.remark
    await _recheck_schedule_access(request, db, principal, [])
    await db.commit()
    return {"id": row.id, "message": f"假期类型「{row.name}」已保存。"}


@router.delete("/attendance/leave-types/{type_id}", response_model=dict)
async def delete_leave_type(
    type_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """停用假期类型。已有请假记录引用时只能停用，不能物理删除。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(LeaveType, type_id)
    if row is None:
        raise NotFound("假期类型不存在")
    if row.status=='active':
        from app.services.exempt_execution import protect_catalog as protect_source
        try:await protect_source(db)
        except ValueError as exc:raise NotFound(str(exc)) from None
    in_use = (
        await db.execute(
            select(func.count(LeaveRecord.id)).where(LeaveRecord.leave_type == row.key)
        )
    ).scalar_one()
    quota_exists = await db.scalar(select(LeaveQuota.id).where(LeaveQuota.leave_type == row.key).limit(1))
    if quota_exists and not in_use:
        row.status = 'disabled'
        await _recheck_schedule_access(request, db, principal, [])
        await db.commit()
        return {'id': row.id, 'message': f'“{row.name}”已停用，原额度记录保留。'}
    if in_use:
        row.status = "disabled"
        await _recheck_schedule_access(request, db, principal, [])
        await db.commit()
        return {
            "id": row.id,
            "message": f"假期类型「{row.name}」有 {in_use} 条请假记录引用，已停用而非删除。",
        }
    await db.delete(row)
    await _recheck_schedule_access(request, db, principal, [])
    await db.commit()
    return {"message": f"假期类型「{row.name}」已删除。"}


# ---------- 日类型判定（重算共用） ----------
async def load_day_type_map(
    db: DbSession, start: date, end: date,
) -> dict[date, str]:
    """日期 → day_type：holiday_calendar 优先；其余按周末推断（周六日=rest）。"""
    out: dict[date, str] = {}
    day = start
    while day <= end:
        out[day] = DAY_TYPE_REST if day.weekday() >= 5 else DAY_TYPE_WORK
        day = date.fromordinal(day.toordinal() + 1)
    rows = (await db.execute(
        select(HolidayCalendar).where(
            HolidayCalendar.holiday_date >= start,
            HolidayCalendar.holiday_date <= end,
        )
    )).scalars().all()
    for r in rows:
        if r.kind == "holiday":
            out[r.holiday_date] = DAY_TYPE_HOLIDAY
        else:  # 调休补班日：即使周末也是工作日
            out[r.holiday_date] = DAY_TYPE_WORK
    return out


async def load_approved_leave_intervals(db: DbSession, start: date, end: date, employee_ids=None):
    """保留原请假连续区间；连同次日记录读取，供夜班跨日求交集。"""
    from app.services.leave_work_minutes import LeaveInterval
    query = select(LeaveRecord).where(
        LeaveRecord.status == "approved",
        LeaveRecord.start_date <= end + timedelta(days=2),
        LeaveRecord.end_date >= start,
    )
    if employee_ids is not None:
        query = query.where(LeaveRecord.employee_id.in_(employee_ids))
    rows = (await db.execute(query.execution_options(populate_existing=True))).scalars().all()
    out = {}
    for r in rows:
        out.setdefault(r.employee_id, []).append(LeaveInterval(
            r.start_date, r.end_date, r.start_minute, r.end_minute))
    return out


# ---------- W13 反馈④⑤⑩：假期额度（计算/发放/查看）与考勤月报 ----------

class QuotaGrantItem(BaseModel):
    employee_id: int
    leave_type: str = Field(min_length=1, max_length=24)
    granted_days: float = Field(ge=0, le=366)
    remark: str | None = Field(default=None, max_length=300)


class QuotaGrantRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    items: list[QuotaGrantItem] = Field(min_length=1, max_length=500)


def _leave_quota_row_out(r, types) -> dict:
    kind = types.get(r.leave_type)
    return {
        **leave_balance_settings.display_amounts(r, kind),
        "id": r.id, "employee_id": r.employee_id,
        "leave_type": r.leave_type,
        "leave_type_label": kind.name if kind else LEAVE_TYPES.get(r.leave_type, "假别待核对"),
        "year": r.year,
        "granted_days": float(r.granted_days),
        "used_days": float(r.used_days),
        "reserved_days": float(r.reserved_days),
        "remaining_days": float(r.granted_days - r.used_days - r.reserved_days),
        "source": r.source,
        "remark": r.remark,
    }


@router.get("/attendance/leave-quotas", response_model=dict)
async def list_leave_quotas(
    db: DbSession, principal: CurrentPrincipal,
    year: int = Query(..., ge=2000, le=2100),
    leave_type: str | None = Query(default=None, max_length=24),
    employee_id: int | None = Query(default=None),
    on_date: date | None = None,
) -> dict:
    """假期额度账本（反馈⑩：额度报表；反馈④⑤：额度的计算与占用）。"""
    if not principal.has_permission("leave:read"):
        raise Forbidden("leave:read")
    access = await employee_access(db, principal)
    conds = [LeaveQuota.employee_id.in_(access.employee_ids()), LeaveQuota.year == year]
    if leave_type:
        conds.append(LeaveQuota.leave_type == leave_type)
    if employee_id is not None:
        conds.append(LeaveQuota.employee_id == employee_id)
    rows = (await db.execute(
        select(LeaveQuota).where(*conds).order_by(LeaveQuota.employee_id, LeaveQuota.leave_type)
    )).scalars().all()
    name_map = {r.key: r for r in (
        await db.execute(select(LeaveType))).scalars().all()}
    from app.models.system import Employee
    employee_names = dict((await db.execute(select(Employee.id, Employee.name).where(
        Employee.id.in_([r.employee_id for r in rows])))).all())
    from zoneinfo import ZoneInfo
    from app.services.comp_leave_usage import annual_views
    comp = await annual_views(db, rows, name_map, on_date or datetime.now(ZoneInfo('Asia/Shanghai')).date())
    return {"items": [{**_leave_quota_row_out(r, name_map), **comp.get(r.id, {}),
                       "employee_name": employee_names.get(r.employee_id)} for r in rows]}


@router.get('/attendance/leave-quotas/{quota_id}/overtime-credits')
async def overtime_quota_history(quota_id: int, db: DbSession, principal: CurrentPrincipal, on_date: date | None = None):
    if not principal.has_permission('leave:read'):
        raise Forbidden('leave:read')
    access = await employee_access(db, principal)
    quota = await access.record(db, LeaveQuota, quota_id, '额度不存在或无权查看')
    from app.services.comp_credit import history
    from zoneinfo import ZoneInfo
    return await history(db, quota, on_date or datetime.now(ZoneInfo('Asia/Shanghai')).date())


class QuotaReviewRequest(BaseModel):
    preview_token: str = Field(min_length=64, max_length=64)
    historical_days: str = Field(min_length=1, max_length=24)
    reason: str = Field(min_length=1, max_length=1000)


async def _review_quota(db, principal, quota_id):
    if not principal.has_permission('leave:write') or not principal.has_permission('leave:read'):
        raise Forbidden('leave:write')
    access = await employee_access(db, principal)
    return await access.record(db, LeaveQuota, quota_id, '额度不存在或无权处理')


@router.get('/attendance/leave-quotas/{quota_id}/review')
async def preview_quota_review(quota_id: int, db: DbSession, principal: CurrentPrincipal):
    quota = await _review_quota(db, principal, quota_id)
    from app.services.leave_usage import lock_employee
    from app.services.leave_reconciliation import preview
    await lock_employee(db, quota.employee_id)
    await db.refresh(quota)
    return await preview(db, quota)


@router.post('/attendance/leave-quotas/{quota_id}/review')
async def confirm_quota_review(quota_id: int, payload: QuotaReviewRequest, request: Request, db: DbSession, principal: CurrentPrincipal):
    quota = await _review_quota(db, principal, quota_id)
    employee_ids = [quota.employee_id]
    from app.services.leave_reconciliation import confirm
    from app.services.leave_usage import LeaveUsageError
    from app.api.auth import ApiError
    try:
        result = await confirm(db, quota, payload.preview_token, payload.historical_days, payload.reason, principal.user_id)
        await _recheck_schedule_access(request, db, principal, employee_ids)
        await db.commit()
        return result
    except LeaveUsageError as exc:
        await db.rollback()
        raise ApiError('QUOTA_REVIEW_NOT_SAVED', str(exc), status=409)


@router.post("/attendance/leave-quotas/grant", response_model=dict)
async def grant_leave_quotas(
    payload: QuotaGrantRequest, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """发放额度（手工/固定，upsert 同员工同假类同年）。"""
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")

    access = await employee_access(db, principal)
    employee_ids = [i.employee_id for i in payload.items]
    await access.require_ids(db, employee_ids)
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    count = 0
    for it in sorted(payload.items, key=lambda it: (it.employee_id, it.leave_type)):
        from app.api.leave_actions import apply_leave_usage
        await apply_leave_usage(db, 'set_grant', it.employee_id, it.leave_type, payload.year,
                                it.granted_days, 'manual', it.remark)
        count += 1
    await _recheck_schedule_access(request, db, principal, employee_ids)
    await db.commit()
    return {"count": count, "message": f"已发放/更新 {count} 条 {payload.year} 年度额度"}


@router.post("/attendance/leave-quotas/calculate-annual", response_model=dict)
async def calculate_annual_quota(
    request: Request, db: DbSession, principal: CurrentPrincipal,
    year: int = Query(..., ge=2000, le=2100),
) -> dict:
    """按司龄自动计算年假额度（反馈④：年假额度有计算依据）。

    对所有在职员工：取 quota_calc_mode=tenure 的假期类型，
    按入职日期满 N 年匹配分档，upsert 额度（source=tenure）。
    """
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.system import Employee
    from app.services.leave_quota import annual_quota_by_tenure, parse_tenure_rules

    tenure_types = (await db.execute(
        select(LeaveType).where(
            LeaveType.quota_calc_mode == "tenure", LeaveType.status == "active",
        )
    )).scalars().all()
    has_statutory_annual = any(lt.key == 'annual' for lt in tenure_types)
    tenure_types = [lt for lt in tenure_types if lt.key != 'annual']
    annual_note = '法定年休假请按员工累计工作年限核实后，单独登记额度。' if has_statutory_annual else ''
    if not tenure_types and has_statutory_annual:
        raise NotFound(annual_note)
    if not tenure_types:
        raise NotFound("没有配置「按司龄计算」的假期类型。请先在假期类型中设置额度计算方式。")
    employees = (await db.execute(
        select(Employee).where(Employee.status.in_(("probation", "active")))
    )).scalars().all()
    access = await employee_access(db, principal)
    employee_ids = [e.id for e in employees]
    await access.require_ids(db, employee_ids)
    count = 0
    for emp in sorted(employees, key=lambda e: e.id):
        hire = employment_day(emp.hire_date) if isinstance(emp.hire_date, datetime) else emp.hire_date
        for lt in tenure_types:
            rules = parse_tenure_rules(lt.annual_tenure_rules)
            if not rules:
                continue
            days = annual_quota_by_tenure(hire, rules, on_date=date(year, 1, 1))
            from app.api.leave_actions import apply_leave_usage
            await apply_leave_usage(db, 'set_grant', emp.id, lt.key, year, days, 'tenure', f'按司龄自动计算（入职 {hire}）')
            count += 1
    await _recheck_schedule_access(request, db, principal, employee_ids)
    await db.commit()
    return {
        "count": count,
        "message": f"已按司龄计算 {len(employees)} 名员工的 {count} 条额度（{year} 年度）。{annual_note}",
    }


@router.get("/attendance/monthly-report", response_model=dict)
async def monthly_report(
    db: DbSession, principal: CurrentPrincipal,
    period: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    keyword: str | None = Query(default=None, max_length=64),
) -> dict:
    """考勤月报按员工和月份汇总。有请假查看权限时返回假别分布。"""
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")
    can_read_leave = principal.has_permission("leave:read")

    from app.models.system import Department, Employee
    from app.services.leave_quota import period_bounds

    access = await employee_access(db, principal)
    start, end = period_bounds(period)
    scope = select(Employee.id).where(access.predicate())
    if not access.unrestricted:
        from app.models.secondment import EmployeeSecondment
        borrowed = select(EmployeeSecondment.employee_id).where(EmployeeSecondment.cancelled_at.is_(None),
            EmployeeSecondment.start_date <= end, EmployeeSecondment.end_date >= start)
        scope = scope.where(Employee.id.not_in(borrowed))
    conds = [AttendanceMonthSummary.employee_id.in_(scope), AttendanceMonthSummary.period == period]
    if keyword:
        like = f"%{keyword}%"
        conds.append(or_(Employee.name.ilike(like), Employee.employee_no.ilike(like)))
    rows = (await db.execute(
        select(AttendanceMonthSummary, Employee, Department)
        .join(Employee, Employee.id == AttendanceMonthSummary.employee_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*conds)
        .order_by(Employee.employee_no)
    )).all()
    from app.services.exempt_attendance_result import month_payload as month_exempt_payload
    from app.services.attendance_inputs import month_status
    from app.services.attendance_closing_month import current as closing_month
    from app.services.attendance_freshness import AttendanceInputError
    closed_ids=set((await db.scalars(select(DailyAttendance.employee_id).where(
        DailyAttendance.employee_id.in_(scope),DailyAttendance.work_date.between(start,end),
        or_(DailyAttendance.closing_result.is_not(None),DailyAttendance.closing_basis.is_not(None))).distinct())).all())
    # 未保存过月报也能读到核定后的汇总，不为了展示而改写锁定期间资料。
    present={s.employee_id for s,_,_ in rows}
    extra=select(Employee,Department).outerjoin(Department,Department.id==Employee.department_id).where(
        Employee.id.in_(closed_ids-present))
    if keyword:extra=extra.where(or_(Employee.name.ilike(like),Employee.employee_no.ilike(like)))
    from types import SimpleNamespace
    for employee,department in (await db.execute(extra)).all():
        empty=SimpleNamespace(employee_id=employee.id,period=period,should_come_days=0,actual_days=0,
            workday_ot_minutes=0,restday_ot_minutes=0,holiday_ot_minutes=0,late_minutes=0,
            early_leave_minutes=0,absent_days=0,missing_punch_days=0,leave_days_by_type=None)
        rows.append((empty,employee,department))
    rows.sort(key=lambda r:r[1].employee_no)
    items = []
    for s, e, d in rows:
        verified=None
        if s.employee_id in closed_ids:
            try:
                verified=await closing_month(db,s.employee_id,start,end)
                needs_refresh=None
            except AttendanceInputError as exc:
                needs_refresh=str(exc)
        else:
            needs_refresh=await month_status(db,s,start,end)
        loaded_snapshot = getattr(s, 'input_snapshot', None)
        punctuality = verified
        if punctuality is None and isinstance(loaded_snapshot, dict):
            saved = loaded_snapshot.get('punctuality')
            punctuality = saved if isinstance(saved, dict) else None
        attendance_result = verified if s.employee_id in closed_ids else month_exempt_payload(s)
        if attendance_result is not None and not can_read_leave:
            attendance_result = {key: value for key, value in attendance_result.items() if key != "leave_days_by_type"}
        item = {
            "uses_daily_closing": verified is not None,
            "stored_summary_available": s.employee_id in present,
            "needs_refresh": bool(needs_refresh), "refresh_message": needs_refresh,
            "employee_id": s.employee_id,
            "employee_name": e.name,
            "employee_no": e.employee_no,
            "department_name": d.name if d else None,
            "period": s.period,
            "should_come_days": float(s.should_come_days),
            "actual_days": float(s.actual_days),
            "attendance_result": attendance_result,
            "workday_ot_minutes": s.workday_ot_minutes,
            "restday_ot_minutes": s.restday_ot_minutes,
            "holiday_ot_minutes": s.holiday_ot_minutes,
            "late_minutes": s.late_minutes,
            "early_leave_minutes": s.early_leave_minutes,
            "actual_late_minutes": (punctuality or {}).get('actual_late_minutes'),
            "actual_early_leave_minutes": (punctuality or {}).get('actual_early_leave_minutes'),
            "absent_days": float(s.absent_days),
            "missing_punch_days": s.missing_punch_days,
        }
        if can_read_leave:
            item["leave_days_by_type"] = json.loads(s.leave_days_by_type) if s.leave_days_by_type else {}
        items.append(item)
    if can_read_leave:
        # 原月报和锁定后的核定结果可能不同。只给每一行附上自身用到的名称。
        keys_by_row = [set(row["leave_days_by_type"] or {}) |
                       set((row["attendance_result"] or {}).get("leave_days_by_type") or {})
                       for row in items]
        names = await visible_leave_names(db, {k for keys in keys_by_row for k in keys})
        for row, keys in zip(items, keys_by_row):
            row["leave_type_labels"] = {k: names[k] for k in sorted(keys)}
    return {"period": period, "items": items}


@router.post("/attendance/monthly-report/generate", response_model=dict)
async def generate_monthly_report(
    request: Request, db: DbSession, principal: CurrentPrincipal,
    period: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
) -> dict:
    """生成/刷新指定月份的考勤月报（幂等 upsert）。

    聚合 daily_attendance + 已批准请假（按假别分类）。
    """
    if not principal.has_permission("attendance:calculate"):
        raise Forbidden("attendance:calculate")

    from datetime import date as _date

    from app.services.leave_quota import period_bounds

    from app.services.attendance_freshness import lock_sources, lock_employees
    from app.models.system import Employee
    await lock_sources(db)
    month_people = await lock_employees(db, list((await db.execute(select(Employee.id))).scalars()))
    start, end = period_bounds(period)
    day_rows = (await db.execute(
        select(DailyAttendance).where(
            DailyAttendance.work_date >= start,
            DailyAttendance.work_date <= end,
        )
    )).scalars().all()
    leave_rows = (await db.execute(
        select(LeaveRecord).where(
            LeaveRecord.status == "approved",
            LeaveRecord.start_date <= end,
            LeaveRecord.end_date >= start,
        )
    )).scalars().all()

    # 已有排班或打卡但整月尚无日报的员工，也必须先补齐计算，不能被月报静默漏掉。
    input_ids = set((await db.execute(select(ShiftSchedule.employee_id).where(
        ShiftSchedule.work_date >= start, ShiftSchedule.work_date <= end))).scalars())
    input_ids.update((await db.execute(select(PunchRecord.employee_id).where(
        PunchRecord.work_date >= start, PunchRecord.work_date <= end,
        PunchRecord.effective()))).scalars())
    target_ids = input_ids | {r.employee_id for r in day_rows} | {r.employee_id for r in leave_rows}
    access = await employee_access(db, principal)
    spans = [(employee_id, start, end) for employee_id in target_ids]
    await require_attendance_dates(db, access, spans)
    from app.services.attendance_locks import protect
    await protect(db, target_ids, start, end)

    from app.services.attendance_inputs import month_snapshot
    from app.services.attendance_freshness import AttendanceInputError
    from app.api.auth import ApiError
    try:
        report_snapshots={eid:await month_snapshot(db,eid,start,end)
                          for eid in sorted(target_ids)}
    except AttendanceInputError as exc:
        await db.rollback()
        raise ApiError('MONTHLY_ATTENDANCE_NOT_CURRENT',str(exc),status=409)
    from app.services.employment_cutoffs import filter_work_rows, work_range
    try:
        day_rows = await filter_work_rows(db, day_rows)
    except ValueError as exc:
        raise ApiError('MONTHLY_EMPLOYMENT_DATES',str(exc),status=409) from None
    people = {person.id:person for person in month_people if person.id in target_ids}
    # 聚合日表
    agg: dict[int, dict] = {}
    for r in day_rows:
        a = agg.setdefault(r.employee_id, {
            "std": 0, "act": 0, "wd_ot": 0, "rd_ot": 0, "h_ot": 0,
            "late": 0, "early": 0, "absent": 0, "missing": 0, "should": 0,
        })
        if r.standard_minutes > 0:
            a["should"] += 1
        a["std"] += r.standard_minutes
        a["act"] += r.actual_minutes
        a["wd_ot"] += r.workday_ot_minutes
        a["rd_ot"] += r.restday_ot_minutes
        a["h_ot"] += r.holiday_ot_minutes
        a["late"] += r.late_minutes
        a["early"] += r.early_leave_minutes
        if r.is_absent:
            a["absent"] += 1
        if r.is_missing_punch:
            a["missing"] += 1
    # 出勤天数：按 8h = 1 天折算（不足一天按比例，保留 1 位小数）
    daily_work_minutes = 480
    for a in agg.values():
        a["actual_days"] = round(a["act"] / daily_work_minutes, 1)

    from app.services.exempt_attendance_result import month_summary
    effective_summaries={eid:month_summary([r for r in day_rows if r.employee_id==eid]) for eid in target_ids}
    from app.services.public_attendance_result import month_summary as public_summary
    public_summaries={eid:public_summary([r for r in day_rows if r.employee_id==eid]) for eid in target_ids}
    # 按假别请假天数
    leave_days: dict[int, dict[str, float]] = {}
    for lv in leave_rows:
        days = float(lv.leave_days) or 0
        # 只计入落在该月的天数（跨月按整单天数近似：起止均月内则全计）
        first,last = work_range(people[lv.employee_id],start,end)
        if lv.start_date >= first and lv.end_date <= last:
            d = days
        else:
            overlap_start = max(lv.start_date, first)
            overlap_end = min(lv.end_date, last)
            span = (overlap_end - overlap_start).days + 1
            total = (lv.end_date - lv.start_date).days + 1
            d = round(days * span / max(1, total), 2)
        if d > 0:
            leave_days.setdefault(lv.employee_id, {})
            leave_days[lv.employee_id][lv.leave_type] = round(
                leave_days[lv.employee_id].get(lv.leave_type, 0) + d, 2)

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    now = _date.today()
    emp_ids = set(agg) | set(leave_days)
    count = 0
    for emp_id in emp_ids:
        a = agg.get(emp_id, {})
        ld = json.dumps(leave_days.get(emp_id, {}), ensure_ascii=False)
        stmt = pg_insert(AttendanceMonthSummary).values(
            input_snapshot=report_snapshots[emp_id],
            exempt_summary=effective_summaries.get(emp_id),
            public_summary=public_summaries.get(emp_id),
            employee_id=emp_id, period=period,
            should_come_days=Decimal(str(a.get("should", 0))),
            actual_days=Decimal(str(a.get("actual_days", 0))),
            workday_ot_minutes=a.get("wd_ot", 0),
            restday_ot_minutes=a.get("rd_ot", 0),
            holiday_ot_minutes=a.get("h_ot", 0),
            late_minutes=a.get("late", 0),
            early_leave_minutes=a.get("early", 0),
            absent_days=Decimal(str(a.get("absent", 0))),
            missing_punch_days=a.get("missing", 0),
            leave_days_by_type=ld,
            calculated_at=datetime.now().astimezone(),
        ).on_conflict_do_update(
            index_elements=["employee_id", "period"],
            set_={
                "exempt_summary": pg_insert(AttendanceMonthSummary).excluded.exempt_summary,
                "public_summary": pg_insert(AttendanceMonthSummary).excluded.public_summary,
                "input_snapshot": pg_insert(AttendanceMonthSummary).excluded.input_snapshot,
                "calculated_at": pg_insert(AttendanceMonthSummary).excluded.calculated_at,
                "should_come_days": pg_insert(AttendanceMonthSummary).excluded.should_come_days,
                "actual_days": pg_insert(AttendanceMonthSummary).excluded.actual_days,
                "workday_ot_minutes": pg_insert(AttendanceMonthSummary).excluded.workday_ot_minutes,
                "restday_ot_minutes": pg_insert(AttendanceMonthSummary).excluded.restday_ot_minutes,
                "holiday_ot_minutes": pg_insert(AttendanceMonthSummary).excluded.holiday_ot_minutes,
                "late_minutes": pg_insert(AttendanceMonthSummary).excluded.late_minutes,
                "early_leave_minutes": pg_insert(AttendanceMonthSummary).excluded.early_leave_minutes,
                "absent_days": pg_insert(AttendanceMonthSummary).excluded.absent_days,
                "missing_punch_days": pg_insert(AttendanceMonthSummary).excluded.missing_punch_days,
                "leave_days_by_type": pg_insert(AttendanceMonthSummary).excluded.leave_days_by_type,
            },
        )
        await db.execute(stmt)
        count += 1
    await _recheck_schedule_access(request, db, principal, spans=spans)
    await db.commit()
    return {"count": count, "period": period,
            "message": f"月报已生成/刷新：{period}，{count} 名员工（重复执行结果一致）"}


# ---------- W13 反馈⑨：加班规则管理 ----------

def _ot_rule_out(r: OvertimeRule) -> dict:
    """加班规则行序列化（W15 v2 全字段）。"""
    import json as _json

    scope_values: list[int] = []
    try:
        scope_values = _json.loads(r.scope_values) if r.scope_values else []
    except Exception:
        scope_values = []
    rest_segments: list[list[str]] = []
    try:
        rest_segments = _json.loads(r.rest_fixed_segments) if r.rest_fixed_segments else []
    except Exception:
        rest_segments = []
    return {
        "id": r.id, "code": r.code, "name": r.name, "rule_type": r.rule_type,
        "min_minutes": r.min_minutes, "round_minutes": r.round_minutes,
        "pay_mode": r.pay_mode, "ratio": float(r.ratio),
        "compensatory_ratio": float(r.compensatory_ratio),
        "need_approval": r.need_approval,
        "max_minutes_per_month": getattr(r, "max_minutes_per_month", 0) or 0,
        "status": r.status, "remark": r.remark,
        # v2
        "scope_type": r.scope_type, "scope_values": scope_values,
        "judge_mode": r.judge_mode,
        "punch_window_start_min": r.punch_window_start_min,
        "punch_window_end_min": r.punch_window_end_min,
        "overlap_punch_required": r.overlap_punch_required,
        "step_minutes": r.step_minutes,
        "max_minutes_per_day": r.max_minutes_per_day,
        "belong_mode": r.belong_mode,
        "fixed_belong_mode": r.fixed_belong_mode,
        "type_judge": r.type_judge,
        "carry_mode": r.carry_mode,
        "min_apply_hours": float(r.min_apply_hours or 0),
        "apply_in_advance_days": r.apply_in_advance_days,
        "apply_max_defer_days": r.apply_max_defer_days,
        "max_minutes_per_week": r.max_minutes_per_week,
        "show_month_accumulate": r.show_month_accumulate,
        "rest_deduct_mode": r.rest_deduct_mode, "rest_when": r.rest_when,
        "rest_deduct_scope": r.rest_deduct_scope,
        "rest_fixed_segments": rest_segments,
        "rest_reduce_full_minutes": r.rest_reduce_full_minutes,
        "rest_reduce_deduct_minutes": r.rest_reduce_deduct_minutes,
        "business_trip_punch_mode": r.business_trip_punch_mode,
        "effective_date": r.effective_date.isoformat() if r.effective_date else None,
    }


def _apply_ot_v2(row: OvertimeRule, payload: "OvertimeRuleIn") -> None:
    """把 v2 字段写入 ORM 行（create/update 共用）。"""
    import json as _json

    row.scope_type = payload.scope_type
    row.scope_values = _json.dumps(payload.scope_values or []) if payload.scope_values is not None else None
    row.judge_mode = payload.judge_mode
    row.punch_window_start_min = payload.punch_window_start_min
    row.punch_window_end_min = payload.punch_window_end_min
    row.overlap_punch_required = payload.overlap_punch_required
    row.step_minutes = payload.step_minutes
    row.max_minutes_per_day = payload.max_minutes_per_day
    row.belong_mode = payload.belong_mode
    row.fixed_belong_mode = payload.fixed_belong_mode
    row.type_judge = payload.type_judge
    row.carry_mode = payload.carry_mode
    row.min_apply_hours = Decimal(str(payload.min_apply_hours))
    row.apply_in_advance_days = payload.apply_in_advance_days
    row.apply_max_defer_days = payload.apply_max_defer_days
    row.max_minutes_per_week = payload.max_minutes_per_week
    row.show_month_accumulate = payload.show_month_accumulate
    row.rest_deduct_mode = payload.rest_deduct_mode
    row.rest_when = payload.rest_when
    row.rest_deduct_scope = payload.rest_deduct_scope
    row.rest_fixed_segments = (
        _json.dumps(payload.rest_fixed_segments) if payload.rest_fixed_segments else None)
    row.rest_reduce_full_minutes = payload.rest_reduce_full_minutes
    row.rest_reduce_deduct_minutes = payload.rest_reduce_deduct_minutes
    row.business_trip_punch_mode = payload.business_trip_punch_mode
    # 生效日期校验（文档 §8：不可早于 3 个月前）
    if payload.effective_date is not None:
        from app.services.overtime_engine import validate_effective_date
        err = validate_effective_date(
            payload.effective_date, today=date.today())
        if err:
            raise NotFound(err)
    row.effective_date = payload.effective_date


class OvertimeRuleIn(BaseModel):
    code: str = Field(min_length=1, max_length=32, pattern="^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=64)
    rule_type: str = Field(pattern="^(workday|restday|holiday)$")
    min_minutes: int = Field(default=30, ge=0, le=480)
    round_minutes: int = Field(default=30, ge=1, le=240)
    pay_mode: str = "ot_pay"

    @field_validator("pay_mode")
    @classmethod
    def one_compensation_method(cls, value: str) -> str:
        return validate_pay_mode(value)
    ratio: float = Field(default=1.5, ge=1.0, le=10)
    compensatory_ratio: float = Field(default=1.0, ge=0.1, le=10)
    need_approval: bool = True
    # W14 反馈④：每人每月加班时长上限（分钟），0=不限（劳动法建议 36h=2160）
    max_minutes_per_month: int = Field(default=0, ge=0, le=10000)
    remark: str | None = Field(default=None, max_length=300)
    # ---- W15 加班规则 v2（复刻 iHR360 文档） ----
    scope_type: str = Field(default="department", pattern="^(employee|position|department)$")
    scope_values: list[int] | None = None
    judge_mode: str = Field(
        default="approval_only",
        pattern="^(approval_only|approval_n_punch_intersection|approval_n_punch_min|punch_only)$",
    )
    punch_window_start_min: int = Field(default=60, ge=0, le=1440)
    punch_window_end_min: int = Field(default=60, ge=0, le=1440)
    overlap_punch_required: bool = False
    step_minutes: int = Field(default=30, ge=0, le=480)
    max_minutes_per_day: int = Field(default=0, ge=0, le=1440)
    belong_mode: str = Field(
        default="natural_split",
        pattern="^(start_day|end_day|natural_split|nearest_shift|"
                "nearest_workday_shift|workday_first)$",
    )
    fixed_belong_mode: str = Field(
        default="schedule_day", pattern="^(natural_split|schedule_day)$")
    type_judge: str = Field(
        default="self", pattern="^(self|schedule_calendar|work_calendar)$")
    carry_mode: str = Field(
        default="belong_date",
        pattern="^(update_date|belong_date|effective_date|apply_start_date)$")
    min_apply_hours: float = Field(default=0, ge=0, le=24)
    apply_in_advance_days: int = Field(default=0, ge=0, le=90)
    apply_max_defer_days: int = Field(default=0, ge=0, le=365)
    max_minutes_per_week: int = Field(default=0, ge=0, le=10000)
    show_month_accumulate: bool = False
    rest_deduct_mode: str = Field(default="none", pattern="^(self_decide|none|direct)$")
    rest_when: str = Field(default="on_calc", pattern="^(on_submit|on_calc)$")
    rest_deduct_scope: str = Field(
        default="shift_segment", pattern="^(shift_segment|fixed_segment|fixed_amount)$")
    rest_fixed_segments: list[list[str]] | None = None  # [["HH:MM","HH:MM"],...]
    rest_reduce_full_minutes: int = Field(default=0, ge=0, le=1440)
    rest_reduce_deduct_minutes: int = Field(default=0, ge=0, le=1440)
    business_trip_punch_mode: str = Field(
        default="system_overlap", pattern="^(system_overlap|self_choose|rest_as_punch)$")
    effective_date: date | None = None


@router.get("/attendance/overtime-rules", response_model=list[dict])
async def list_overtime_rules(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    can_manage = principal.has_permission(OVERTIME_RULE_MANAGE)
    if not (can_manage or principal.has_permission("attendance:read")):
        raise Forbidden("attendance:read")
    rows = (await db.execute(
        select(OvertimeRule).order_by(OvertimeRule.id)
    )).scalars().all()
    visible = await visible_settings(db, principal, rows)
    return [dict(_ot_rule_out(r), can_manage=can_manage) for r in visible]


@router.post("/attendance/overtime-rules", status_code=201, response_model=dict)
async def create_overtime_rule(
    payload: OvertimeRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission(OVERTIME_RULE_MANAGE):
        raise Forbidden(OVERTIME_RULE_MANAGE)
    await validate_settings_people(db, principal, payload)
    exists = (await db.execute(
        select(OvertimeRule).where(OvertimeRule.code == payload.code)
    )).scalar_one_or_none()
    if exists is not None:
        raise NotFound(f"加班规则编码「{payload.code}」已存在")
    row = OvertimeRule(
        code=payload.code, name=payload.name, rule_type=payload.rule_type,
        min_minutes=payload.min_minutes, round_minutes=payload.round_minutes,
        pay_mode=payload.pay_mode, ratio=Decimal(str(payload.ratio)),
        compensatory_ratio=Decimal(str(payload.compensatory_ratio)),
        need_approval=payload.need_approval,
        max_minutes_per_month=payload.max_minutes_per_month, remark=payload.remark,
    )
    _apply_ot_v2(row, payload)
    db.add(row)
    await _recheck_schedule_access(request, db, principal, [])
    await validate_settings_people(db, principal, payload)
    await db.commit()
    return {"id": row.id, "message": f"加班规则「{row.name}」已创建。"}


@router.put("/attendance/overtime-rules/{rule_id}", response_model=dict)
async def update_overtime_rule(
    rule_id: int, payload: OvertimeRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission(OVERTIME_RULE_MANAGE):
        raise Forbidden(OVERTIME_RULE_MANAGE)
    row = await db.scalar(select(OvertimeRule).where(OvertimeRule.id == rule_id)
                          .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise NotFound("加班规则不存在")
    await require_settings_access(db, principal, row)
    original = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values)
    await validate_settings_people(db, principal, payload)
    if row.code != payload.code:
        other = (await db.execute(
            select(OvertimeRule).where(OvertimeRule.code == payload.code)
        )).scalar_one_or_none()
        if other is not None:
            raise NotFound(f"加班规则编码「{payload.code}」已被使用，请换一个编码")
    row.code = payload.code
    row.name = payload.name
    row.rule_type = payload.rule_type
    row.min_minutes = payload.min_minutes
    row.round_minutes = payload.round_minutes
    row.pay_mode = payload.pay_mode
    row.ratio = Decimal(str(payload.ratio))
    row.compensatory_ratio = Decimal(str(payload.compensatory_ratio))
    row.need_approval = payload.need_approval
    row.max_minutes_per_month = payload.max_minutes_per_month
    row.remark = payload.remark
    _apply_ot_v2(row, payload)
    await _recheck_schedule_access(request, db, principal, [])
    await require_settings_access(db, principal, original)
    await validate_settings_people(db, principal, payload)
    await db.commit()
    return {"id": row.id, "message": f"加班规则「{row.name}」已保存。"}


@router.delete("/attendance/overtime-rules/{rule_id}", response_model=dict)
async def disable_overtime_rule(
    rule_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission(OVERTIME_RULE_MANAGE):
        raise Forbidden(OVERTIME_RULE_MANAGE)
    row = await db.scalar(select(OvertimeRule).where(OvertimeRule.id == rule_id)
                          .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise NotFound("加班规则不存在")
    await require_settings_access(db, principal, row)
    row.status = "disabled"
    await _recheck_schedule_access(request, db, principal, [])
    await require_settings_access(db, principal, row)
    await db.commit()
    return {"message": f"加班规则「{row.name}」已停用。"}


@router.post("/attendance/overtime-rules/{rule_id}/enable", response_model=dict)
async def enable_overtime_rule(
    rule_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """重新启用已停用的加班规则（W16：停用规则此前无法恢复/编辑）。"""
    if not principal.has_permission(OVERTIME_RULE_MANAGE):
        raise Forbidden(OVERTIME_RULE_MANAGE)
    row = await db.scalar(select(OvertimeRule).where(OvertimeRule.id == rule_id)
                          .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise NotFound("加班规则不存在")
    await require_settings_access(db, principal, row)
    try:
        validate_pay_mode(row.pay_mode)
    except ValueError as exc:
        raise NotFound(str(exc)) from None
    if row.status == "active":
        await _recheck_schedule_access(request, db, principal, [])
        await require_settings_access(db, principal, row)
        return {"id": row.id, "message": f"加班规则「{row.name}」已是启用状态，本次未重复处理。", "idempotent": True}
    row.status = "active"
    await _recheck_schedule_access(request, db, principal, [])
    await require_settings_access(db, principal, row)
    await db.commit()
    return {"id": row.id, "message": f"加班规则「{row.name}」已启用。", "idempotent": False}


@router.get('/attendance/schedule/weekly-warnings')
async def weekly_warnings(db:DbSession,principal:CurrentPrincipal,start_date:date,end_date:date,employee_id:int|None=None):
    if not principal.has_permission('attendance:read'):raise Forbidden('attendance:read')
    if end_date<start_date or (end_date-start_date).days>61:raise NotFound('请选择先后正确、最长62天的日期范围')
    access=await employee_access(db,principal)
    if employee_id is not None:await access.require_ids(db,[employee_id])
    from app.models.system import Employee
    from app.services.schedule_week import evaluate,candidates,verify_scope
    ids=set();unknown_scope=False
    for row,event in await candidates(db):
        if row.start_date<=end_date and start_date<=row.end_date:
            try:verify_scope(row);ids.update(row.employee_ids)
            except ValueError:unknown_scope=True
    if employee_id is not None:ids={employee_id}
    # 权限过滤先于任何工时或归属资料查询。
    stmt=select(Employee.id).where(access.predicate())
    if not unknown_scope or employee_id is not None:stmt=stmt.where(Employee.id.in_(ids))
    visible=(await db.scalars(stmt)).all()
    targets=[];day=start_date
    while day<=end_date:
        targets.extend((eid,day) for eid in visible);day+=timedelta(days=1)
    return {'items':await evaluate(db,targets)}


@router.get('/attendance/schedule/period-warnings')
async def period_warnings(db:DbSession,principal:CurrentPrincipal,start_date:date,end_date:date,employee_id:int|None=None):
    if not principal.has_permission('attendance:read'):raise Forbidden('attendance:read')
    if end_date<start_date or (end_date-start_date).days>61:raise NotFound('请选择先后正确、最长62天的日期范围')
    access=await employee_access(db,principal)
    if employee_id is not None:await access.require_ids(db,[employee_id])
    from app.models.system import Employee
    from app.services.schedule_period import evaluate,candidates,verify_scope
    ids=set();unknown_scope=False
    for row,event in await candidates(db):
        if row.start_date<=end_date and start_date<=row.end_date:
            try:verify_scope(row);ids.update(row.employee_ids)
            except ValueError:unknown_scope=True
    if employee_id is not None:ids={employee_id}
    # 权限过滤先于任何工时或归属资料查询。
    stmt=select(Employee.id).where(access.predicate())
    if not unknown_scope or employee_id is not None:stmt=stmt.where(Employee.id.in_(ids))
    visible=(await db.scalars(stmt)).all()
    targets=[];day=start_date
    while day<=end_date:
        targets.extend((eid,day) for eid in visible);day+=timedelta(days=1)
    return {'items':await evaluate(db,targets)}
