"""W15 考勤设置 API：工作日历/排班分组/打卡方式/补卡规则/考勤周期/
异常提醒/排班合规/考勤豁免 的管理端点（复刻 iHR360 考勤设置页）。

全部 attendance:read / attendance:write 权限；均幂等友好、软停用优先。
"""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from functools import lru_cache
from app.core.attendance_timezones import AttendanceTimezoneError, available_timezone_keys, parse_timezone
from app.api.auth import ApiError

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, StrictInt, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.attendance import (
    AttendanceExempt,
    AttendanceGroup,
    AttendancePeriod,
    ComprehensiveHoursRule,
    ExceptionAlertRule,
    MakeupRule,
    OutingRule,
    PunchMethod,
    ScheduleCompliance,
    WorkCalendar,
)
from app.models.system import Employee
from app.services.comprehensive_hours import MONTH as COMPREHENSIVE_PERIOD_MONTH
from app.services.employee_access import employee_access
from app.services.settings_access import MESSAGE, visible_settings, require_settings_access, validate_settings_people

router = APIRouter(prefix="/api/v1/attendance/settings", tags=["attendance-settings"])


async def _recheck_settings_write(request, db, principal, *, original_scope=None, payload=None):
    # 不能只在来源闸门后检查：默认值切换及目标行写入也可能继续等待。
    await db.flush()
    await current_login(request, db, lock=True)
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    if original_scope is not None:
        await require_settings_access(db, principal, original_scope)
    if payload is not None:
        await validate_settings_people(db, principal, payload)


@router.get('/selector-options')
async def selector_options(db: DbSession, principal: CurrentPrincipal) -> dict:
    """仅提供考勤选用的部门、职位名称，不借选项接口开放人事档案。"""
    if not any(principal.has_permission(code) for code in
               ('attendance:read', 'attendance:write', 'attendance:overtime_rule_manage')):
        raise Forbidden('attendance:read')
    from sqlalchemy import or_
    from app.models.system import Department, Position
    access = await employee_access(db, principal)
    departments_query = select(Department).where(Department.status == 'active')
    if not access.unrestricted:
        departments_query = departments_query.where(Department.id.in_(access.departments))
    departments = (await db.scalars(departments_query.order_by(Department.id))).all()
    department_ids = [d.id for d in departments]
    positions_query = select(Position).where(Position.status == 'active')
    positions_query = positions_query.where(or_(Position.department_id.in_(department_ids), Position.department_id.is_(None))
        if access.unrestricted else Position.department_id.in_(department_ids))
    positions = (await db.scalars(positions_query.order_by(Position.id))).all()
    return { 'departments': [{'id': d.id, 'name': d.name} for d in departments],
             'positions': [{'id': p.id, 'name': p.name} for p in positions] }


class PublicOutingPreviewIn(BaseModel):
    model_config={'extra':'forbid'}
    source_id:StrictInt=Field(gt=0)
    version_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    start_date:date
    end_date:date


@router.post('/public-outing-preview')
async def public_outing_preview(payload:PublicOutingPreviewIn,db:DbSession,principal:CurrentPrincipal):
    from datetime import date,timedelta
    from app.api.rule_versions import require_manager
    from app.services.attendance_freshness import lock_sources
    from app.services.public_outing_preview import evaluate
    await require_manager(db,principal)
    if payload.start_date<=date.min+timedelta(days=2) or payload.end_date>=date.max-timedelta(days=2) or not 0<=(payload.end_date-payload.start_date).days<=30:
        raise NotFound('请选择不超过31天的有效日期范围')
    if len(set(payload.employee_ids))!=len(payload.employee_ids):raise NotFound('员工名单不能重复')
    await lock_sources(db)
    employees={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(payload.employee_ids),Employee.status.in_(['active','probation'])).order_by(Employee.id))).all()}
    if set(employees)!=set(payload.employee_ids):raise NotFound('员工不存在或已停用，请重新选择')
    try:return await evaluate(db,employees,payload.start_date,payload.end_date,payload.version_id,payload.expected_digest,payload.source_id)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:raise NotFound('公出预览暂无法核对：'+str(exc)) from None


@router.get("/specialist-candidates")
async def specialist_candidates(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    """排班专员候选（考勤管理员可读的轻量账号清单：user_id + 姓名）。"""
    _require_read(principal)
    from sqlalchemy import func as _func

    from app.models.system import User as _User

    access = await employee_access(db, principal)
    rows = (await db.execute(
        select(_User.id, _func.coalesce(_User.display_name, _User.username))
        .where(_User.status == "active", True if access.unrestricted else _User.employee_id.in_(access.employee_ids()))
        .order_by(_User.id)
        .limit(500)
    )).all()
    return [{"user_id": r[0], "name": r[1]} for r in rows]


def _require_read(principal: CurrentPrincipal) -> None:
    if not principal.has_permission("attendance:read"):
        raise Forbidden("attendance:read")


def _require_write(principal: CurrentPrincipal) -> None:
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")


@router.get("/capabilities")
async def list_capabilities(principal: CurrentPrincipal) -> dict:
    # 仅发布通用能力说明，不含人员、设置内容或权限扩大。
    if not any(principal.has_permission(code) for code in
               ("attendance:read", "portal:access", "attendance:overtime_rule_manage")):
        raise Forbidden("attendance:read")
    from app.services.attendance_capabilities import capabilities
    return capabilities()


# ---------- 工作日历 ----------


class CalendarIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    rest_kind: str = Field(default="weekly", pattern="^(weekly|monthly|none)$")
    rest_weekdays: str | None = Field(default=None, max_length=16, description="如 '5,6'（0=周一）")
    rest_month_days: str | None = Field(default=None, max_length=64, description="如 '1,8,15,22'")
    sync_legal_holiday: bool = True
    holiday_region: str | None = Field(default=None, max_length=32)
    rest_shift_id: int | None = None
    special_dates: list[dict] | None = None
    is_default: bool = False


def _cal_out(c: WorkCalendar) -> dict:
    return {
        "id": c.id, "name": c.name, "rest_kind": c.rest_kind,
        "rest_weekdays": c.rest_weekdays, "rest_month_days": c.rest_month_days,
        "sync_legal_holiday": c.sync_legal_holiday,
        "holiday_region": c.holiday_region,
        "rest_shift_id": c.rest_shift_id,
        "special_dates": json.loads(c.special_dates) if c.special_dates else [],
        "is_default": c.is_default,
    }


@router.get("/calendars")
async def list_calendars(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(WorkCalendar).order_by(WorkCalendar.id))).scalars().all()
    return [_cal_out(c) for c in rows]


@router.post("/calendars", status_code=201)
async def create_calendar(payload: CalendarIn, request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    dup = (await db.execute(
        select(WorkCalendar).where(WorkCalendar.name == payload.name)
    )).scalar_one_or_none()
    if dup is not None:
        raise NotFound(f"工作日历「{payload.name}」已存在（名称唯一）")
    if payload.is_default:
        for r in (await db.execute(select(WorkCalendar).where(WorkCalendar.is_default))).scalars():
            r.is_default = False
    row = WorkCalendar(
        name=payload.name, rest_kind=payload.rest_kind,
        rest_weekdays=payload.rest_weekdays, rest_month_days=payload.rest_month_days,
        sync_legal_holiday=payload.sync_legal_holiday, holiday_region=payload.holiday_region,
        rest_shift_id=payload.rest_shift_id,
        special_dates=json.dumps(payload.special_dates, ensure_ascii=False) if payload.special_dates else None,
        is_default=payload.is_default,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal)
    await db.commit()
    return {"id": row.id, "message": f"工作日历「{row.name}」已创建。"}


@router.put("/calendars/{cal_id}")
async def update_calendar(
    cal_id: int, payload: CalendarIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(WorkCalendar, cal_id)
    if row is None:
        raise NotFound("工作日历不存在")
    row.name = payload.name
    row.rest_kind = payload.rest_kind
    row.rest_weekdays = payload.rest_weekdays
    row.rest_month_days = payload.rest_month_days
    row.sync_legal_holiday = payload.sync_legal_holiday
    row.holiday_region = payload.holiday_region
    row.rest_shift_id = payload.rest_shift_id
    row.special_dates = json.dumps(payload.special_dates, ensure_ascii=False) if payload.special_dates else None
    if payload.is_default:
        for r in (await db.execute(select(WorkCalendar).where(WorkCalendar.is_default))).scalars():
            if r.id != cal_id:
                r.is_default = False
    row.is_default = payload.is_default
    await _recheck_settings_write(request, db, principal)
    await db.commit()
    return {"id": row.id, "message": f"工作日历「{row.name}」已保存。"}


# ---------- 打卡方式 ----------


class PunchMethodIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: str = Field(pattern="^(location|wifi|machine|self)$")
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    radius_meters: int | None = Field(default=None, ge=10, le=10000)
    wifi_name: str | None = Field(default=None, max_length=64)
    wifi_mac: str | None = Field(default=None, max_length=32)
    wifi_entries: list[dict] | None = None
    photo_required: bool = False
    is_default: bool = False
    enabled: bool = True


@router.get("/punch-methods")
async def list_punch_methods(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(PunchMethod).order_by(PunchMethod.id))).scalars().all()
    return [{
        "id": m.id, "name": m.name, "kind": m.kind,
        "latitude": float(m.latitude) if m.latitude else None,
        "longitude": float(m.longitude) if m.longitude else None,
        "radius_meters": m.radius_meters, "wifi_name": m.wifi_name, "wifi_mac": m.wifi_mac,
        "wifi_entries": json.loads(m.wifi_entries) if m.wifi_entries else [],
        "photo_required": m.photo_required,
        "is_default": m.is_default, "enabled": m.enabled,
    } for m in rows]


@router.post("/punch-methods", status_code=201)
async def create_punch_method(
    payload: PunchMethodIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = PunchMethod(
        name=payload.name, kind=payload.kind,
        latitude=payload.latitude, longitude=payload.longitude,
        radius_meters=payload.radius_meters,
        wifi_name=payload.wifi_name, wifi_mac=payload.wifi_mac,
        wifi_entries=json.dumps(payload.wifi_entries, ensure_ascii=False) if payload.wifi_entries else None,
        photo_required=payload.photo_required,
        is_default=payload.is_default, enabled=payload.enabled,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal)
    await db.commit()
    return {"id": row.id, "message": f"打卡方式「{row.name}」已创建。"}


@router.put("/punch-methods/{pm_id}")
async def update_punch_method(
    pm_id: int, payload: PunchMethodIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(PunchMethod, pm_id)
    if row is None:
        raise NotFound("打卡方式不存在")
    row.name = payload.name
    row.kind = payload.kind
    row.latitude = payload.latitude
    row.longitude = payload.longitude
    row.radius_meters = payload.radius_meters
    row.wifi_name = payload.wifi_name
    row.wifi_mac = payload.wifi_mac
    row.wifi_entries = json.dumps(payload.wifi_entries, ensure_ascii=False) if payload.wifi_entries else None
    row.photo_required = payload.photo_required
    row.is_default = payload.is_default
    row.enabled = payload.enabled
    await _recheck_settings_write(request, db, principal)
    await db.commit()
    return {"id": row.id, "message": f"打卡方式「{row.name}」已保存。"}


# ---------- 排班分组 ----------


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    calendar_id: int | None = None
    shift_ids: list[int] | None = None
    default_shift_id: int | None = None
    auto_default_shift_id: int | None = None
    employee_can_choose_shift: bool = False
    multi_shift_per_day: bool = False
    photo_required: bool = False
    outside_policy: str = Field(default="outing", pattern="^(outing|forbid|approve)$")
    outside_photo: bool = False
    outside_face: bool = False
    timezone: str = Field(default="UTC+8", max_length=32)
    punch_method_ids: list[int] | None = None
    specialist_user_id: int | None = None
    scope_type: str = Field(default="department", pattern="^(employee|position|department)$")
    scope_relation: str = Field(default="or", pattern="^(or|and)$")
    position_ids: list[int] | None = None
    scope_values: list[int] | None = None


@lru_cache(maxsize=1)
def group_region_names() -> tuple[str, ...]:
    return tuple(available_timezone_keys())


def check_group_timezone(value: str) -> None:
    try:
        parse_timezone(value)
    except AttendanceTimezoneError as error:
        raise ApiError('GROUP_TIMEZONE_INVALID', str(error), 422) from error


@router.get("/group-timezones")
async def group_timezones(principal: CurrentPrincipal) -> dict:
    _require_read(principal)
    return {"regions": group_region_names()}


@router.get("/groups")
async def list_groups(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(AttendanceGroup).order_by(AttendanceGroup.id))).scalars().all()
    rows = await visible_settings(db, principal, rows)
    # 排班专员姓名（回显用）
    from sqlalchemy import func as _func

    from app.models.system import User as _User

    sp_ids = {g.specialist_user_id for g in rows if g.specialist_user_id}
    sp_names: dict[int, str] = {}
    if sp_ids:
        for r in (await db.execute(
            select(_User.id, _func.coalesce(_User.display_name, _User.username))
            .where(_User.id.in_(sp_ids))
        )).all():
            sp_names[r[0]] = r[1]
    return [{
        "id": g.id, "name": g.name, "calendar_id": g.calendar_id,
        "shift_ids": json.loads(g.shift_ids) if g.shift_ids else [],
        "default_shift_id": g.default_shift_id,
        "auto_default_shift_id": g.auto_default_shift_id,
        "employee_can_choose_shift": g.employee_can_choose_shift,
        "multi_shift_per_day": g.multi_shift_per_day,
        "photo_required": g.photo_required,
        "outside_policy": g.outside_policy,
        "outside_photo": g.outside_photo,
        "outside_face": g.outside_face,
        "timezone": g.timezone,
        "punch_method_ids": json.loads(g.punch_method_ids) if g.punch_method_ids else [],
        "specialist_user_id": g.specialist_user_id,
        "specialist_name": sp_names.get(g.specialist_user_id),
        "scope_type": g.scope_type,
        "scope_relation": g.scope_relation,
        "position_ids": json.loads(g.position_ids) if g.position_ids else [],
        "scope_values": json.loads(g.scope_values) if g.scope_values else [],
        "status": g.status,
    } for g in rows]


@router.post("/groups", status_code=201)
async def create_group(payload: GroupIn, request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    check_group_timezone(payload.timezone)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await validate_settings_people(db, principal, payload)
    row = AttendanceGroup(
        name=payload.name, calendar_id=payload.calendar_id,
        shift_ids=json.dumps(payload.shift_ids) if payload.shift_ids else None,
        default_shift_id=payload.default_shift_id,
        auto_default_shift_id=payload.auto_default_shift_id,
        employee_can_choose_shift=payload.employee_can_choose_shift,
        multi_shift_per_day=payload.multi_shift_per_day,
        photo_required=payload.photo_required,
        outside_policy=payload.outside_policy,
        outside_photo=payload.outside_photo,
        outside_face=payload.outside_face,
        timezone=payload.timezone,
        punch_method_ids=json.dumps(payload.punch_method_ids) if payload.punch_method_ids else None,
        specialist_user_id=payload.specialist_user_id,
        scope_type=payload.scope_type,
        scope_relation=payload.scope_relation,
        position_ids=json.dumps(payload.position_ids) if payload.position_ids else None,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"排班分组「{row.name}」已创建。"}


@router.put("/groups/{group_id}")
async def update_group(
    group_id: int, payload: GroupIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(AttendanceGroup, group_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    await validate_settings_people(db, principal, payload)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values,
        position_ids=row.position_ids, specialist_user_id=row.specialist_user_id,
        exclude_employee_ids=getattr(row, 'exclude_employee_ids', None))
    if payload.timezone != row.timezone:
        check_group_timezone(payload.timezone)
    row.name = payload.name
    row.calendar_id = payload.calendar_id
    row.shift_ids = json.dumps(payload.shift_ids) if payload.shift_ids else None
    row.default_shift_id = payload.default_shift_id
    row.auto_default_shift_id = payload.auto_default_shift_id
    row.employee_can_choose_shift = payload.employee_can_choose_shift
    row.multi_shift_per_day = payload.multi_shift_per_day
    row.photo_required = payload.photo_required
    row.outside_policy = payload.outside_policy
    row.outside_photo = payload.outside_photo
    row.outside_face = payload.outside_face
    row.timezone = payload.timezone
    row.punch_method_ids = json.dumps(payload.punch_method_ids) if payload.punch_method_ids else None
    row.specialist_user_id = payload.specialist_user_id
    row.scope_type = payload.scope_type
    row.scope_relation = payload.scope_relation
    row.position_ids = json.dumps(payload.position_ids) if payload.position_ids else None
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"排班分组「{row.name}」已保存。"}


# ---------- 补卡规则 ----------


class MakeupRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    is_default: bool = False
    allow_makeup: bool = True
    allow_both_punches: bool = False
    allow_punch_correction: bool = False
    require_reason: bool = False
    reasons: list[str] | None = None
    belong_mode: str = Field(default="schedule_day", pattern="^(schedule_day|natural_day)$")
    monthly_limit: int = Field(default=0, ge=0, le=99)
    monthly_limit_start_day: int | None = Field(default=None, ge=1, le=31)
    daily_limit: int = Field(default=0, ge=0, le=99)
    defer_days_limit: int = Field(default=0, ge=0, le=365)
    deadline_mode: str = Field(
        default="natural_days", pattern="^(natural_days|current_month|next_month_n_day)$",
    )
    next_month_deadline_day: int | None = Field(default=None, ge=1, le=31)
    allowed_types: str | None = Field(default=None, max_length=64)
    hint_mode: str = Field(default="none", pattern="^(none|recent_days|whole_month)$")
    hint_recent_days: int | None = Field(default=None, ge=1, le=92)
    work_time_only: bool = False
    scope_type: str = Field(default="department", pattern="^(employee|position|department)$")
    scope_values: list[int] | None = None


@router.get("/makeup-rules")
async def list_makeup_rules(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(MakeupRule).order_by(MakeupRule.id))).scalars().all()
    rows = await visible_settings(db, principal, rows)
    return [{
        "id": m.id, "name": m.name, "is_default": m.is_default,
        "allow_makeup": m.allow_makeup, "allow_both_punches": m.allow_both_punches,
        "allow_punch_correction": m.allow_punch_correction, "require_reason": m.require_reason,
        "reasons": json.loads(m.reasons) if m.reasons else [],
        "belong_mode": m.belong_mode, "monthly_limit": m.monthly_limit,
        "monthly_limit_start_day": m.monthly_limit_start_day,
        "daily_limit": m.daily_limit, "defer_days_limit": m.defer_days_limit,
        "deadline_mode": m.deadline_mode,
        "next_month_deadline_day": m.next_month_deadline_day,
        "allowed_types": m.allowed_types,
        "hint_mode": m.hint_mode, "hint_recent_days": m.hint_recent_days,
        "work_time_only": m.work_time_only, "scope_type": m.scope_type,
        "scope_values": json.loads(m.scope_values) if m.scope_values else [],
        "status": m.status,
    } for m in rows]


@router.post("/makeup-rules", status_code=201)
async def create_makeup_rule(
    payload: MakeupRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await validate_settings_people(db, principal, payload)
    if (payload.allow_both_punches or payload.allow_punch_correction) and not (await employee_access(db, principal)).unrestricted:
        raise Forbidden('attendance:write', '请由有全公司考勤权限的 HR 开启双侧补卡或已有打卡更正')
    row = MakeupRule(
        name=payload.name, is_default=payload.is_default,
        allow_makeup=payload.allow_makeup, allow_both_punches=payload.allow_both_punches,
        allow_punch_correction=payload.allow_punch_correction, require_reason=payload.require_reason,
        reasons=json.dumps(payload.reasons, ensure_ascii=False) if payload.reasons else None,
        belong_mode=payload.belong_mode, monthly_limit=payload.monthly_limit,
        monthly_limit_start_day=payload.monthly_limit_start_day,
        daily_limit=payload.daily_limit, defer_days_limit=payload.defer_days_limit,
        deadline_mode=payload.deadline_mode,
        next_month_deadline_day=payload.next_month_deadline_day,
        allowed_types=payload.allowed_types,
        hint_mode=payload.hint_mode, hint_recent_days=payload.hint_recent_days,
        work_time_only=payload.work_time_only, scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"补卡规则「{row.name}」已创建。"}


@router.put("/makeup-rules/{rule_id}")
async def update_makeup_rule(
    rule_id: int, payload: MakeupRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(MakeupRule, rule_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    await validate_settings_people(db, principal, payload)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values)
    row.name = payload.name
    row.is_default = payload.is_default
    row.allow_makeup = payload.allow_makeup
    if 'allow_both_punches' in payload.model_fields_set and payload.allow_both_punches != row.allow_both_punches:
        if not (await employee_access(db, principal)).unrestricted:
            raise Forbidden('attendance:write', '请由有全公司考勤权限的 HR 修改双侧补卡设置')
        row.allow_both_punches = payload.allow_both_punches
    row.require_reason = payload.require_reason
    if 'allow_punch_correction' in payload.model_fields_set and payload.allow_punch_correction != row.allow_punch_correction:
        if not (await employee_access(db, principal)).unrestricted:
            raise Forbidden('attendance:write', '请由有全公司考勤权限的 HR 修改已有打卡更正设置')
        row.allow_punch_correction = payload.allow_punch_correction
    row.reasons = json.dumps(payload.reasons, ensure_ascii=False) if payload.reasons else None
    row.belong_mode = payload.belong_mode
    row.monthly_limit = payload.monthly_limit
    row.monthly_limit_start_day = payload.monthly_limit_start_day
    row.daily_limit = payload.daily_limit
    row.defer_days_limit = payload.defer_days_limit
    row.deadline_mode = payload.deadline_mode
    row.next_month_deadline_day = payload.next_month_deadline_day
    row.allowed_types = payload.allowed_types
    row.hint_mode = payload.hint_mode
    row.hint_recent_days = payload.hint_recent_days
    row.work_time_only = payload.work_time_only
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"补卡规则「{row.name}」已保存。"}


# ---------- 考勤周期 ----------


class PeriodIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    start_day: int = Field(ge=1, le=31)
    end_day: int = Field(ge=1, le=62, description="跨月时 >31 表示次月 (end_day-31) 号")
    cross_month: bool = False
    lock_mode: str = Field(default="manual", pattern="^(manual|auto)$")
    auto_lock_days: int | None = Field(default=None, ge=1, le=60)
    require_confirm: bool = False
    notify_employee: bool = False
    pending_doc_action: str = Field(default="keep", pattern="^(void|keep)$")
    lock_restrict: bool = False
    locked_types: str | None = Field(default=None, max_length=128)
    exclude_employee_ids: list[int] | None = None
    scope_type: str = Field(default="all", pattern="^(all|department|position|employee_type)$")
    scope_values: list[int] | None = None
    is_default: bool = False


@router.get("/periods")
async def list_periods(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(AttendancePeriod).order_by(AttendancePeriod.id))).scalars().all()
    rows = await visible_settings(db, principal, rows)
    return [{
        "id": p.id, "name": p.name, "start_day": p.start_day, "end_day": p.end_day,
        "cross_month": p.cross_month, "lock_mode": p.lock_mode,
        "auto_lock_days": p.auto_lock_days, "require_confirm": p.require_confirm,
        "notify_employee": p.notify_employee,
        "pending_doc_action": p.pending_doc_action,
        "lock_restrict": p.lock_restrict, "locked_types": p.locked_types,
        "exclude_employee_ids": json.loads(p.exclude_employee_ids) if p.exclude_employee_ids else [],
        "scope_type": p.scope_type,
        "scope_values": json.loads(p.scope_values) if p.scope_values else [],
        "is_default": p.is_default, "locked": p.locked, "status": p.status,
    } for p in rows]


@router.post("/periods", status_code=201)
async def create_period(payload: PeriodIn, request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await validate_settings_people(db, principal, payload)
    row = AttendancePeriod(
        name=payload.name, start_day=payload.start_day, end_day=payload.end_day,
        cross_month=payload.cross_month, lock_mode=payload.lock_mode,
        auto_lock_days=payload.auto_lock_days, require_confirm=payload.require_confirm,
        notify_employee=payload.notify_employee,
        pending_doc_action=payload.pending_doc_action,
        lock_restrict=payload.lock_restrict, locked_types=payload.locked_types,
        exclude_employee_ids=json.dumps(payload.exclude_employee_ids) if payload.exclude_employee_ids else None,
        scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
        is_default=payload.is_default,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"考勤周期「{row.name}」已创建。"}


@router.put("/periods/{period_id}")
async def update_period(
    period_id: int, payload: PeriodIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(AttendancePeriod, period_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    await validate_settings_people(db, principal, payload)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values,
                                     exclude_employee_ids=row.exclude_employee_ids)
    if (row.start_day, row.end_day) != (payload.start_day, payload.end_day):
        raise NotFound("考勤周期创建后起止时间不可修改；如需调整请停用本周期后重新创建（对标 iHR360）")
    row.name = payload.name
    row.cross_month = payload.cross_month
    row.lock_mode = payload.lock_mode
    row.auto_lock_days = payload.auto_lock_days
    row.require_confirm = payload.require_confirm
    row.notify_employee = payload.notify_employee
    row.pending_doc_action = payload.pending_doc_action
    row.lock_restrict = payload.lock_restrict
    row.locked_types = payload.locked_types
    row.exclude_employee_ids = json.dumps(payload.exclude_employee_ids) if payload.exclude_employee_ids else None
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    row.is_default = payload.is_default
    await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"考勤周期「{row.name}」已保存。"}


@router.post("/periods/{period_id}/lock", status_code=200)
async def lock_period(
    period_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """锁定周期（运行态）：锁定后按配置限制单据申请。幂等。"""
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(AttendancePeriod, period_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    row.locked = True
    await _recheck_settings_write(request, db, principal, original_scope=row)
    await db.commit()
    from app.services.attendance_capabilities import notice
    return {"id": row.id, "message": f"考勤周期「{row.name}」已保存锁定标记。" + notice('period')}


@router.post("/periods/{period_id}/unlock", status_code=200)
async def unlock_period(
    period_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(AttendancePeriod, period_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    row.locked = False
    await _recheck_settings_write(request, db, principal, original_scope=row)
    await db.commit()
    from app.services.attendance_capabilities import notice
    return {"id": row.id, "message": f"考勤周期「{row.name}」已清除锁定标记。" + notice('period')}


# ---------- 异常提醒规则 ----------


class AlertRuleIn(BaseModel):
    target: str = Field(pattern="^(employee|mgr_leader|dept_leader|schedule_specialist)$")
    alert_type: str = Field(
        default="attendance", pattern="^(attendance|missed_punch|schedule_forget)$",
    )
    alert_time: str | None = Field(default=None, max_length=8)
    cycle: str = Field(default="week", pattern="^(day|week|month)$")
    weekdays: str | None = Field(default=None, max_length=16)
    month_day: int | None = Field(default=None, ge=1, le=31)
    scope: str = Field(
        default="this_week",
        pattern="^(this_week|last_week|last_workday|this_month|last_month)$",
    )
    channels: str = Field(default="app", pattern="^(app|email|app,email)$")
    enabled: bool = True


@router.get("/alert-rules")
async def list_alert_rules(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(ExceptionAlertRule).order_by(ExceptionAlertRule.id))).scalars().all()
    return [{
        "id": a.id, "target": a.target,
        "alert_type": a.alert_type, "alert_time": a.alert_time,
        "cycle": a.cycle, "weekdays": a.weekdays,
        "month_day": a.month_day, "scope": a.scope, "channels": a.channels,
        "enabled": a.enabled,
    } for a in rows]


@router.post("/alert-rules", status_code=201)
async def create_alert_rule(
    payload: AlertRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = ExceptionAlertRule(
        target=payload.target, alert_type=payload.alert_type,
        alert_time=payload.alert_time,
        cycle=payload.cycle, weekdays=payload.weekdays,
        month_day=payload.month_day, scope=payload.scope,
        channels=payload.channels, enabled=payload.enabled,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal)
    await db.commit()
    return {"id": row.id, "message": "异常提醒规则已创建。"}


@router.put("/alert-rules/{rule_id}")
async def update_alert_rule(
    rule_id: int, payload: AlertRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(ExceptionAlertRule, rule_id)
    if row is None:
        raise NotFound("异常提醒规则不存在")
    row.target = payload.target
    row.alert_type = payload.alert_type
    row.alert_time = payload.alert_time
    row.cycle = payload.cycle
    row.weekdays = payload.weekdays
    row.month_day = payload.month_day
    row.scope = payload.scope
    row.channels = payload.channels
    row.enabled = payload.enabled
    await _recheck_settings_write(request, db, principal)
    await db.commit()
    return {"id": row.id, "message": "异常提醒规则已保存。"}


# ---------- 排班合规 ----------


class ComplianceIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    edit_window: str = Field(
        default="this_month",
        pattern="^(last_month|this_month|next_n_days|day_of_month)$",
    )
    edit_window_days: StrictInt | None = Field(default=None, ge=0, le=92)
    weekly_warn_hours: float | None = Field(default=None, ge=0, le=168)
    period_warn_hours: float | None = Field(default=None, ge=0, le=744)
    ot_block_hours: float | None = Field(default=None, ge=0, le=744)
    no_overlap_consecutive_days: bool = False
    rest_day_no_rest_shift: bool = False
    holiday_no_rest_shift: bool = False
    ot_day_rest_only: bool = False
    approval_enabled: bool = False
    notify_employee: bool = False
    notify_specialist: bool = False
    scope_type: str = Field(default="all", pattern="^(all|employee|position|department)$")
    scope_values: list[int] | None = None


    @model_validator(mode='after')
    def check_edit_window(self):
        from app.services.schedule_edit_window_rules import validate_parameter
        validate_parameter(self.edit_window,self.edit_window_days)
        return self


@router.get("/compliances")
async def list_compliances(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(ScheduleCompliance).order_by(ScheduleCompliance.id))).scalars().all()
    rows = await visible_settings(db, principal, rows)
    return [{
        "id": s.id, "name": s.name, "edit_window": s.edit_window,
        "edit_window_days": s.edit_window_days,
        "weekly_warn_hours": float(s.weekly_warn_hours) if s.weekly_warn_hours else None,
        "period_warn_hours": float(s.period_warn_hours) if s.period_warn_hours else None,
        "ot_block_hours": float(s.ot_block_hours) if s.ot_block_hours else None,
        "no_overlap_consecutive_days": s.no_overlap_consecutive_days,
        "rest_day_no_rest_shift": s.rest_day_no_rest_shift,
        "holiday_no_rest_shift": s.holiday_no_rest_shift,
        "ot_day_rest_only": s.ot_day_rest_only,
        "approval_enabled": s.approval_enabled,
        "notify_employee": s.notify_employee, "notify_specialist": s.notify_specialist,
        "scope_type": s.scope_type,
        "scope_values": json.loads(s.scope_values) if s.scope_values else [],
        "status": s.status,
    } for s in rows]


@router.post("/compliances", status_code=201)
async def create_compliance(
    payload: ComplianceIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    await validate_settings_people(db, principal, payload)
    from decimal import Decimal

    row = ScheduleCompliance(
        name=payload.name, edit_window=payload.edit_window,
        edit_window_days=payload.edit_window_days,
        weekly_warn_hours=Decimal(str(payload.weekly_warn_hours)) if payload.weekly_warn_hours is not None else None,
        period_warn_hours=Decimal(str(payload.period_warn_hours)) if payload.period_warn_hours is not None else None,
        ot_block_hours=Decimal(str(payload.ot_block_hours)) if payload.ot_block_hours is not None else None,
        no_overlap_consecutive_days=payload.no_overlap_consecutive_days,
        rest_day_no_rest_shift=payload.rest_day_no_rest_shift,
        holiday_no_rest_shift=payload.holiday_no_rest_shift,
        ot_day_rest_only=payload.ot_day_rest_only,
        approval_enabled=payload.approval_enabled,
        notify_employee=payload.notify_employee, notify_specialist=payload.notify_specialist,
        scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"排班合规规则「{row.name}」已创建。"}


@router.put("/compliances/{rule_id}")
async def update_compliance(
    rule_id: int, payload: ComplianceIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from decimal import Decimal

    row = await db.get(ScheduleCompliance, rule_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    await validate_settings_people(db, principal, payload)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values)
    row.name = payload.name
    row.edit_window = payload.edit_window
    row.edit_window_days = payload.edit_window_days
    row.weekly_warn_hours = Decimal(str(payload.weekly_warn_hours)) if payload.weekly_warn_hours is not None else None
    row.period_warn_hours = Decimal(str(payload.period_warn_hours)) if payload.period_warn_hours is not None else None
    row.ot_block_hours = Decimal(str(payload.ot_block_hours)) if payload.ot_block_hours is not None else None
    row.no_overlap_consecutive_days = payload.no_overlap_consecutive_days
    row.rest_day_no_rest_shift = payload.rest_day_no_rest_shift
    row.holiday_no_rest_shift = payload.holiday_no_rest_shift
    row.ot_day_rest_only = payload.ot_day_rest_only
    row.approval_enabled = payload.approval_enabled
    row.notify_employee = payload.notify_employee
    row.notify_specialist = payload.notify_specialist
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"排班合规规则「{row.name}」已保存。"}


# ---------- 考勤豁免 ----------


class ExemptIn(BaseModel):
    target_type: str = Field(pattern="^(employee|department)$")
    target_id: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=255)


@router.get("/exempts")
async def list_exempts(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(AttendanceExempt).order_by(AttendanceExempt.id))).scalars().all()
    rows = await visible_settings(db, principal, rows)
    out: list[dict] = []
    for e in rows:
        name = None
        if e.target_type == "employee":
            emp = await db.get(Employee, e.target_id)
            name = emp.name if emp else None
        out.append({
            "id": e.id, "target_type": e.target_type, "target_id": e.target_id,
            "target_name": name, "reason": e.reason,
        })
    return out


@router.post("/exempts", status_code=201)
async def create_exempt(payload: ExemptIn, request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    await validate_settings_people(db, principal, payload)
    dup = (await db.execute(
        select(AttendanceExempt).where(
            AttendanceExempt.target_type == payload.target_type,
            AttendanceExempt.target_id == payload.target_id,
        )
    )).scalar_one_or_none()
    if dup is not None:
        raise NotFound("该员工/部门已在豁免名单中")
    row = AttendanceExempt(
        target_type=payload.target_type, target_id=payload.target_id, reason=payload.reason,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": "考勤豁免已添加。"}


@router.put("/exempts/{exempt_id}")
async def update_exempt(exempt_id: int, payload: ExemptIn, request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(AttendanceExempt, exempt_id, with_for_update=True)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    original_scope = SimpleNamespace(target_type=row.target_type, target_id=row.target_id)
    from app.services.exempt_execution import protect_source
    try:await protect_source(db,exempt_id)
    except ValueError as exc:raise NotFound(str(exc)) from None
    await validate_settings_people(db, principal, payload)
    duplicate = await db.scalar(select(AttendanceExempt.id).where(
        AttendanceExempt.id != exempt_id,
        AttendanceExempt.target_type == payload.target_type,
        AttendanceExempt.target_id == payload.target_id,
    ))
    if duplicate is not None:
        raise NotFound("该员工/部门已在豁免名单中")
    row.target_type = payload.target_type
    row.target_id = payload.target_id
    row.reason = payload.reason
    try:
        await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise NotFound("该员工/部门已在豁免名单中")
    return {"id": exempt_id, "message": "考勤豁免设置已更新；已引用的方案须重新核对，旧考勤保留。"}


@router.delete("/exempts/{exempt_id}")
async def delete_exempt(exempt_id: int, request: Request, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(AttendanceExempt, exempt_id, with_for_update=True)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    original_scope = SimpleNamespace(target_type=row.target_type, target_id=row.target_id)
    from app.services.exempt_execution import protect_source
    try:await protect_source(db,exempt_id,deleting=True)
    except ValueError as exc:raise NotFound(str(exc)) from None
    await db.delete(row)
    await _recheck_settings_write(request, db, principal, original_scope=original_scope)
    await db.commit()
    return {"message": "考勤豁免已移除。"}


# ---------- 综合工时规则（W18 对标 iHR360 综合工时） ----------


def _chr_out(r: ComprehensiveHoursRule) -> dict:
    return {
        "id": r.id, "name": r.name,
        "scope_type": r.scope_type, "scope_relation": r.scope_relation,
        "scope_values": json.loads(r.scope_values) if r.scope_values else [],
        "status": r.status,
        "cycle_months": r.cycle_months,
        "standard_hours_mode": r.standard_hours_mode,
        "standard_hours": float(r.standard_hours) if r.standard_hours else None,
        "effective_month": r.effective_month,
        "prorate_mode": r.prorate_mode,
        "settle_mode": r.settle_mode, "settle_n": r.settle_n,
        "overtime_out_mode": r.overtime_out_mode,
        "split_salary_hours": float(r.split_salary_hours) if r.split_salary_hours else None,
        "split_comp_hours": float(r.split_comp_hours) if r.split_comp_hours else None,
        "day_hours_ratio": float(r.day_hours_ratio) if r.day_hours_ratio else None,
        "under_hours_mode": r.under_hours_mode,
        "defer_max_hours": float(r.defer_max_hours) if r.defer_max_hours else None,
        "holiday_hours_mode": r.holiday_hours_mode,
    }


class ComprehensiveHoursIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scope_type: str = Field(default="position", pattern="^(position|employee)$")
    scope_relation: str = Field(default="or", pattern="^(or|and)$")
    scope_values: list[int] | None = None
    cycle_months: int = Field(default=1, ge=1, le=12)
    standard_hours_mode: str = Field(default="fixed", pattern="^(fixed|shift)$")
    standard_hours: float | None = Field(default=None, ge=0, le=2000)
    effective_month: str | None = Field(default=None, max_length=7)
    prorate_mode: str = Field(default="natural_day", pattern="^(natural_day)$")
    settle_mode: str = Field(default="current", pattern="^(current|previous|before_n)$")
    settle_n: int | None = Field(default=None, ge=1, le=24)
    overtime_out_mode: str = Field(default="to_salary", pattern="^(to_salary|to_comp|split)$")
    split_salary_hours: float | None = Field(default=None, ge=0, le=2000)
    split_comp_hours: float | None = Field(default=None, ge=0, le=2000)
    day_hours_ratio: float | None = Field(default=None, ge=1, le=24)
    under_hours_mode: str = Field(
        default="ignore", pattern="^(ignore|defer|comp_offset|comp_offset_overdraft)$",
    )
    defer_max_hours: float | None = Field(default=None, ge=0, le=2000)
    holiday_hours_mode: str = Field(default="natural_day", pattern="^(natural_day|schedule_day)$")


@router.get("/comprehensive-hours")
async def list_comprehensive_hours(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(
        select(ComprehensiveHoursRule).order_by(ComprehensiveHoursRule.id)
    )).scalars().all()
    rows = await visible_settings(db, principal, rows)
    return [_chr_out(r) for r in rows]


class ComprehensiveHoursPeriodIn(BaseModel):
    employee_id: StrictInt = Field(gt=0)
    month: str = Field(pattern=COMPREHENSIVE_PERIOD_MONTH)


class ComprehensiveHoursConfirmIn(ComprehensiveHoursPeriodIn):
    source_digest: str = Field(pattern='^[0-9a-f]{64}$')
    action: str = Field(pattern='^(carry|settle)$')
    reason: str = Field(min_length=1, max_length=300)
    salary_month: str | None = Field(default=None, pattern=COMPREHENSIVE_PERIOD_MONTH)


async def _comprehensive_period_access(db, principal, request, rule_id, employee_id):
    from app.services.attendance_freshness import lock_sources
    from app.services.comprehensive_hours import includes_employee

    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    await lock_sources(db)
    row = await db.scalar(select(ComprehensiveHoursRule).where(ComprehensiveHoursRule.id == rule_id)
                          .with_for_update(read=True).execution_options(populate_existing=True))
    await current_login(request, db)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    access = await employee_access(db, principal)
    person = await access.employee(db, employee_id)
    if includes_employee(row, person) is False:
        raise NotFound(MESSAGE)
    return row, person


@router.post("/comprehensive-hours/{rule_id}/period-preview")
async def comprehensive_hours_period_preview(
    rule_id: int, payload: ComprehensiveHoursPeriodIn, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_read(principal)
    from app.services.comprehensive_hours_settlement import period_preview

    row, person = await _comprehensive_period_access(db, principal, request, rule_id, payload.employee_id)
    return await period_preview(db, row, person, payload.month)


@router.get("/comprehensive-hours/{rule_id}/period-confirmation")
async def comprehensive_hours_period_confirmation(
    rule_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
    employee_id: int = Query(gt=0), month: str = Query(pattern=COMPREHENSIVE_PERIOD_MONTH),
) -> dict | None:
    _require_read(principal)
    from app.services.comprehensive_hours_settlement import conflict, existing, out

    row, person = await _comprehensive_period_access(db, principal, request, rule_id, employee_id)
    try:
        confirmed = await existing(db, row.id, person.id, month)
    except ValueError as exc:
        raise conflict(str(exc)) from None
    return await out(db, confirmed)


@router.post("/comprehensive-hours/{rule_id}/period-confirm")
async def comprehensive_hours_period_confirm(
    rule_id: int, payload: ComprehensiveHoursConfirmIn, request: Request,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_read(principal)
    _require_write(principal)
    from app.services.attendance_freshness import lock_employees
    from app.services.comprehensive_hours_settlement import confirm, conflict, out

    row, person = await _comprehensive_period_access(db, principal, request, rule_id, payload.employee_id)
    [person] = await lock_employees(db, [person.id], no_key=True)
    await current_login(request, db)
    access = await employee_access(db, principal)
    await access.employee(db, person.id)
    try:
        saved = await confirm(db, row, person, payload, principal.user_id,
                              allow_salary_override=principal.has_permission('payroll:calculate'))
    except ValueError as exc:
        raise conflict(str(exc)) from None
    await current_login(request, db, lock=True)
    await access.employee(db, person.id)
    result = await out(db, saved)
    await db.commit()
    return result


@router.post("/comprehensive-hours", status_code=201)
async def create_comprehensive_hours(
    payload: ComprehensiveHoursIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    await validate_settings_people(db, principal, payload)
    from decimal import Decimal

    row = ComprehensiveHoursRule(
        name=payload.name,
        scope_type=payload.scope_type, scope_relation=payload.scope_relation,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
        cycle_months=payload.cycle_months,
        standard_hours_mode=payload.standard_hours_mode,
        standard_hours=Decimal(str(payload.standard_hours)) if payload.standard_hours is not None else None,
        effective_month=payload.effective_month,
        prorate_mode=payload.prorate_mode,
        settle_mode=payload.settle_mode, settle_n=payload.settle_n,
        overtime_out_mode=payload.overtime_out_mode,
        split_salary_hours=Decimal(str(payload.split_salary_hours)) if payload.split_salary_hours is not None else None,
        split_comp_hours=Decimal(str(payload.split_comp_hours)) if payload.split_comp_hours is not None else None,
        day_hours_ratio=Decimal(str(payload.day_hours_ratio)) if payload.day_hours_ratio is not None else None,
        under_hours_mode=payload.under_hours_mode,
        defer_max_hours=Decimal(str(payload.defer_max_hours)) if payload.defer_max_hours is not None else None,
        holiday_hours_mode=payload.holiday_hours_mode,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"综合工时规则「{row.name}」已创建。"}


@router.put("/comprehensive-hours/{rule_id}")
async def update_comprehensive_hours(
    rule_id: int, payload: ComprehensiveHoursIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from decimal import Decimal

    row = await db.get(ComprehensiveHoursRule, rule_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    await validate_settings_people(db, principal, payload)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values)
    row.name = payload.name
    row.scope_type = payload.scope_type
    row.scope_relation = payload.scope_relation
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    row.cycle_months = payload.cycle_months
    row.standard_hours_mode = payload.standard_hours_mode
    row.standard_hours = Decimal(str(payload.standard_hours)) if payload.standard_hours is not None else None
    row.effective_month = payload.effective_month
    row.prorate_mode = payload.prorate_mode
    row.settle_mode = payload.settle_mode
    row.settle_n = payload.settle_n
    row.overtime_out_mode = payload.overtime_out_mode
    row.split_salary_hours = Decimal(str(payload.split_salary_hours)) if payload.split_salary_hours is not None else None
    row.split_comp_hours = Decimal(str(payload.split_comp_hours)) if payload.split_comp_hours is not None else None
    row.day_hours_ratio = Decimal(str(payload.day_hours_ratio)) if payload.day_hours_ratio is not None else None
    row.under_hours_mode = payload.under_hours_mode
    row.defer_max_hours = Decimal(str(payload.defer_max_hours)) if payload.defer_max_hours is not None else None
    row.holiday_hours_mode = payload.holiday_hours_mode
    await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"综合工时规则「{row.name}」已保存。"}


@router.post("/comprehensive-hours/{rule_id}/enable")
async def enable_comprehensive_hours(
    rule_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(ComprehensiveHoursRule, rule_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values)
    row.status = "active"
    await _recheck_settings_write(request, db, principal, original_scope=original_scope)
    await db.commit()
    return {"id": row.id, "message": f"综合工时规则「{row.name}」已启用。"}


# ---------- 公出规则：出差/外出（W18 对标 iHR360 公出规则） ----------


def _outing_out(r: OutingRule) -> dict:
    return {
        "id": r.id, "name": r.name, "kind": r.kind,
        "scope_type": r.scope_type,
        "scope_values": json.loads(r.scope_values) if r.scope_values else [],
        "status": r.status,
        "min_minutes": r.min_minutes, "step_minutes": r.step_minutes,
        "max_minutes": r.max_minutes,
        "punch_required": r.punch_required, "count_rest_days": r.count_rest_days,
    }


class OutingRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: str = Field(pattern="^(trip|outing)$")
    scope_type: str = Field(default="all", pattern="^(all|employee|position|department)$")
    scope_values: list[int] | None = None
    min_minutes: int | None = Field(default=None, ge=0, le=10080)
    step_minutes: int | None = Field(default=None, ge=1, le=1440)
    max_minutes: int | None = Field(default=None, ge=0, le=10080)
    punch_required: bool = False
    count_rest_days: bool = False


@router.get("/outing-rules")
async def list_outing_rules(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(OutingRule).order_by(OutingRule.id))).scalars().all()
    rows = await visible_settings(db, principal, rows)
    return [_outing_out(r) for r in rows]


@router.post("/outing-rules", status_code=201)
async def create_outing_rule(
    payload: OutingRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await validate_settings_people(db, principal, payload)
    row = OutingRule(
        name=payload.name, kind=payload.kind,
        scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
        min_minutes=payload.min_minutes, step_minutes=payload.step_minutes,
        max_minutes=payload.max_minutes,
        punch_required=payload.punch_required, count_rest_days=payload.count_rest_days,
    )
    db.add(row)
    await _recheck_settings_write(request, db, principal, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"公出规则「{row.name}」已创建。"}


@router.put("/outing-rules/{rule_id}")
async def update_outing_rule(
    rule_id: int, payload: OutingRuleIn, request: Request, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row = await db.get(OutingRule, rule_id)
    if row is None:
        raise NotFound(MESSAGE)
    await require_settings_access(db, principal, row)
    await validate_settings_people(db, principal, payload)
    original_scope = SimpleNamespace(scope_type=row.scope_type, scope_values=row.scope_values)
    from app.services.public_attendance_execution import protect_rule
    from app.api.auth import ApiError
    try:await protect_rule(db,rule_id)
    except ValueError as exc:raise ApiError('PUBLIC_ATTENDANCE_INVALID',str(exc),409) from None
    row.name = payload.name
    row.kind = payload.kind
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    row.min_minutes = payload.min_minutes
    row.step_minutes = payload.step_minutes
    row.max_minutes = payload.max_minutes
    row.punch_required = payload.punch_required
    row.count_rest_days = payload.count_rest_days
    await _recheck_settings_write(request, db, principal, original_scope=original_scope, payload=payload)
    await db.commit()
    return {"id": row.id, "message": f"公出规则「{row.name}」已保存。"}
