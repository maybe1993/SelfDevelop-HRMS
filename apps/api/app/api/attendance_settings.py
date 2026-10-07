"""W15 考勤设置 API：工作日历/排班分组/打卡方式/补卡规则/考勤周期/
异常提醒/排班合规/考勤豁免 的管理端点（复刻 iHR360 考勤设置页）。

全部 attendance:read / attendance:write 权限；均幂等友好、软停用优先。
"""
from __future__ import annotations

import json

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.attendance import (
    AttendanceExempt,
    AttendanceGroup,
    AttendancePeriod,
    ExceptionAlertRule,
    MakeupRule,
    PunchMethod,
    ScheduleCompliance,
    WorkCalendar,
)
from app.models.system import Employee

router = APIRouter(prefix="/api/v1/attendance/settings", tags=["attendance-settings"])


@router.get("/specialist-candidates")
async def specialist_candidates(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    """排班专员候选（考勤管理员可读的轻量账号清单：user_id + 姓名）。"""
    _require_read(principal)
    from sqlalchemy import func as _func

    from app.models.system import User as _User

    rows = (await db.execute(
        select(_User.id, _func.coalesce(_User.display_name, _User.username))
        .where(_User.status == "active")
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


# ---------- 工作日历 ----------


class CalendarIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    rest_kind: str = Field(default="weekly", pattern="^(weekly|monthly|none)$")
    rest_weekdays: str | None = Field(default=None, max_length=16, description="如 '5,6'（0=周一）")
    rest_month_days: str | None = Field(default=None, max_length=64, description="如 '1,8,15,22'")
    sync_legal_holiday: bool = True
    rest_shift_id: int | None = None
    special_dates: list[dict] | None = None
    is_default: bool = False


def _cal_out(c: WorkCalendar) -> dict:
    return {
        "id": c.id, "name": c.name, "rest_kind": c.rest_kind,
        "rest_weekdays": c.rest_weekdays, "rest_month_days": c.rest_month_days,
        "sync_legal_holiday": c.sync_legal_holiday,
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
async def create_calendar(payload: CalendarIn, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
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
        sync_legal_holiday=payload.sync_legal_holiday, rest_shift_id=payload.rest_shift_id,
        special_dates=json.dumps(payload.special_dates, ensure_ascii=False) if payload.special_dates else None,
        is_default=payload.is_default,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"工作日历「{row.name}」已创建。"}


@router.put("/calendars/{cal_id}")
async def update_calendar(
    cal_id: int, payload: CalendarIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(WorkCalendar, cal_id)
    if row is None:
        raise NotFound("工作日历不存在")
    row.name = payload.name
    row.rest_kind = payload.rest_kind
    row.rest_weekdays = payload.rest_weekdays
    row.rest_month_days = payload.rest_month_days
    row.sync_legal_holiday = payload.sync_legal_holiday
    row.rest_shift_id = payload.rest_shift_id
    row.special_dates = json.dumps(payload.special_dates, ensure_ascii=False) if payload.special_dates else None
    if payload.is_default:
        for r in (await db.execute(select(WorkCalendar).where(WorkCalendar.is_default))).scalars():
            if r.id != cal_id:
                r.is_default = False
    row.is_default = payload.is_default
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
        "is_default": m.is_default, "enabled": m.enabled,
    } for m in rows]


@router.post("/punch-methods", status_code=201)
async def create_punch_method(
    payload: PunchMethodIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = PunchMethod(
        name=payload.name, kind=payload.kind,
        latitude=payload.latitude, longitude=payload.longitude,
        radius_meters=payload.radius_meters,
        wifi_name=payload.wifi_name, wifi_mac=payload.wifi_mac,
        is_default=payload.is_default, enabled=payload.enabled,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"打卡方式「{row.name}」已创建。"}


@router.put("/punch-methods/{pm_id}")
async def update_punch_method(
    pm_id: int, payload: PunchMethodIn, db: DbSession, principal: CurrentPrincipal,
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
    row.is_default = payload.is_default
    row.enabled = payload.enabled
    await db.commit()
    return {"id": row.id, "message": f"打卡方式「{row.name}」已保存。"}


# ---------- 排班分组 ----------


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    calendar_id: int | None = None
    shift_ids: list[int] | None = None
    default_shift_id: int | None = None
    punch_method_ids: list[int] | None = None
    specialist_user_id: int | None = None
    scope_type: str = Field(default="department", pattern="^(employee|position|department)$")
    scope_values: list[int] | None = None


@router.get("/groups")
async def list_groups(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(AttendanceGroup).order_by(AttendanceGroup.id))).scalars().all()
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
        "punch_method_ids": json.loads(g.punch_method_ids) if g.punch_method_ids else [],
        "specialist_user_id": g.specialist_user_id,
        "specialist_name": sp_names.get(g.specialist_user_id),
        "scope_type": g.scope_type,
        "scope_values": json.loads(g.scope_values) if g.scope_values else [],
        "status": g.status,
    } for g in rows]


@router.post("/groups", status_code=201)
async def create_group(payload: GroupIn, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    row = AttendanceGroup(
        name=payload.name, calendar_id=payload.calendar_id,
        shift_ids=json.dumps(payload.shift_ids) if payload.shift_ids else None,
        default_shift_id=payload.default_shift_id,
        punch_method_ids=json.dumps(payload.punch_method_ids) if payload.punch_method_ids else None,
        specialist_user_id=payload.specialist_user_id,
        scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"排班分组「{row.name}」已创建。"}


@router.put("/groups/{group_id}")
async def update_group(
    group_id: int, payload: GroupIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(AttendanceGroup, group_id)
    if row is None:
        raise NotFound("排班分组不存在")
    row.name = payload.name
    row.calendar_id = payload.calendar_id
    row.shift_ids = json.dumps(payload.shift_ids) if payload.shift_ids else None
    row.default_shift_id = payload.default_shift_id
    row.punch_method_ids = json.dumps(payload.punch_method_ids) if payload.punch_method_ids else None
    row.specialist_user_id = payload.specialist_user_id
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    await db.commit()
    return {"id": row.id, "message": f"排班分组「{row.name}」已保存。"}


# ---------- 补卡规则 ----------


class MakeupRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    is_default: bool = False
    allow_makeup: bool = True
    require_reason: bool = False
    reasons: list[str] | None = None
    belong_mode: str = Field(default="schedule_day", pattern="^(schedule_day|natural_day)$")
    monthly_limit: int = Field(default=0, ge=0, le=99)
    daily_limit: int = Field(default=0, ge=0, le=99)
    defer_days_limit: int = Field(default=0, ge=0, le=365)
    work_time_only: bool = False
    scope_type: str = Field(default="department", pattern="^(employee|position|department)$")
    scope_values: list[int] | None = None


@router.get("/makeup-rules")
async def list_makeup_rules(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(MakeupRule).order_by(MakeupRule.id))).scalars().all()
    return [{
        "id": m.id, "name": m.name, "is_default": m.is_default,
        "allow_makeup": m.allow_makeup, "require_reason": m.require_reason,
        "reasons": json.loads(m.reasons) if m.reasons else [],
        "belong_mode": m.belong_mode, "monthly_limit": m.monthly_limit,
        "daily_limit": m.daily_limit, "defer_days_limit": m.defer_days_limit,
        "work_time_only": m.work_time_only, "scope_type": m.scope_type,
        "scope_values": json.loads(m.scope_values) if m.scope_values else [],
        "status": m.status,
    } for m in rows]


@router.post("/makeup-rules", status_code=201)
async def create_makeup_rule(
    payload: MakeupRuleIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = MakeupRule(
        name=payload.name, is_default=payload.is_default,
        allow_makeup=payload.allow_makeup, require_reason=payload.require_reason,
        reasons=json.dumps(payload.reasons, ensure_ascii=False) if payload.reasons else None,
        belong_mode=payload.belong_mode, monthly_limit=payload.monthly_limit,
        daily_limit=payload.daily_limit, defer_days_limit=payload.defer_days_limit,
        work_time_only=payload.work_time_only, scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"补卡规则「{row.name}」已创建。"}


@router.put("/makeup-rules/{rule_id}")
async def update_makeup_rule(
    rule_id: int, payload: MakeupRuleIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(MakeupRule, rule_id)
    if row is None:
        raise NotFound("补卡规则不存在")
    row.name = payload.name
    row.is_default = payload.is_default
    row.allow_makeup = payload.allow_makeup
    row.require_reason = payload.require_reason
    row.reasons = json.dumps(payload.reasons, ensure_ascii=False) if payload.reasons else None
    row.belong_mode = payload.belong_mode
    row.monthly_limit = payload.monthly_limit
    row.daily_limit = payload.daily_limit
    row.defer_days_limit = payload.defer_days_limit
    row.work_time_only = payload.work_time_only
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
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
    lock_restrict: bool = False
    locked_types: str | None = Field(default=None, max_length=128)
    scope_type: str = Field(default="all", pattern="^(all|department|position|employee_type)$")
    scope_values: list[int] | None = None
    is_default: bool = False


@router.get("/periods")
async def list_periods(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(AttendancePeriod).order_by(AttendancePeriod.id))).scalars().all()
    return [{
        "id": p.id, "name": p.name, "start_day": p.start_day, "end_day": p.end_day,
        "cross_month": p.cross_month, "lock_mode": p.lock_mode,
        "auto_lock_days": p.auto_lock_days, "require_confirm": p.require_confirm,
        "lock_restrict": p.lock_restrict, "locked_types": p.locked_types,
        "scope_type": p.scope_type,
        "scope_values": json.loads(p.scope_values) if p.scope_values else [],
        "is_default": p.is_default, "status": p.status,
    } for p in rows]


@router.post("/periods", status_code=201)
async def create_period(payload: PeriodIn, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    row = AttendancePeriod(
        name=payload.name, start_day=payload.start_day, end_day=payload.end_day,
        cross_month=payload.cross_month, lock_mode=payload.lock_mode,
        auto_lock_days=payload.auto_lock_days, require_confirm=payload.require_confirm,
        lock_restrict=payload.lock_restrict, locked_types=payload.locked_types,
        scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
        is_default=payload.is_default,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"考勤周期「{row.name}」已创建。"}


@router.put("/periods/{period_id}")
async def update_period(
    period_id: int, payload: PeriodIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(AttendancePeriod, period_id)
    if row is None:
        raise NotFound("考勤周期不存在")
    row.name = payload.name
    row.start_day = payload.start_day
    row.end_day = payload.end_day
    row.cross_month = payload.cross_month
    row.lock_mode = payload.lock_mode
    row.auto_lock_days = payload.auto_lock_days
    row.require_confirm = payload.require_confirm
    row.lock_restrict = payload.lock_restrict
    row.locked_types = payload.locked_types
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
    row.is_default = payload.is_default
    await db.commit()
    return {"id": row.id, "message": f"考勤周期「{row.name}」已保存。"}


# ---------- 异常提醒规则 ----------


class AlertRuleIn(BaseModel):
    target: str = Field(pattern="^(employee|mgr_leader|dept_leader|schedule_specialist)$")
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
        "id": a.id, "target": a.target, "cycle": a.cycle, "weekdays": a.weekdays,
        "month_day": a.month_day, "scope": a.scope, "channels": a.channels,
        "enabled": a.enabled,
    } for a in rows]


@router.post("/alert-rules", status_code=201)
async def create_alert_rule(
    payload: AlertRuleIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = ExceptionAlertRule(
        target=payload.target, cycle=payload.cycle, weekdays=payload.weekdays,
        month_day=payload.month_day, scope=payload.scope,
        channels=payload.channels, enabled=payload.enabled,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": "异常提醒规则已创建。"}


@router.put("/alert-rules/{rule_id}")
async def update_alert_rule(
    rule_id: int, payload: AlertRuleIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    row = await db.get(ExceptionAlertRule, rule_id)
    if row is None:
        raise NotFound("异常提醒规则不存在")
    row.target = payload.target
    row.cycle = payload.cycle
    row.weekdays = payload.weekdays
    row.month_day = payload.month_day
    row.scope = payload.scope
    row.channels = payload.channels
    row.enabled = payload.enabled
    await db.commit()
    return {"id": row.id, "message": "异常提醒规则已保存。"}


# ---------- 排班合规 ----------


class ComplianceIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    edit_window: str = Field(
        default="this_month",
        pattern="^(last_month|this_month|next_n_days|day_of_month)$",
    )
    edit_window_days: int | None = Field(default=None, ge=0, le=92)
    weekly_warn_hours: float | None = Field(default=None, ge=0, le=168)
    period_warn_hours: float | None = Field(default=None, ge=0, le=744)
    ot_block_hours: float | None = Field(default=None, ge=0, le=744)
    notify_employee: bool = False
    notify_specialist: bool = False
    scope_type: str = Field(default="all", pattern="^(all|employee|position|department)$")
    scope_values: list[int] | None = None


@router.get("/compliances")
async def list_compliances(db: DbSession, principal: CurrentPrincipal) -> list[dict]:
    _require_read(principal)
    rows = (await db.execute(select(ScheduleCompliance).order_by(ScheduleCompliance.id))).scalars().all()
    return [{
        "id": s.id, "name": s.name, "edit_window": s.edit_window,
        "edit_window_days": s.edit_window_days,
        "weekly_warn_hours": float(s.weekly_warn_hours) if s.weekly_warn_hours else None,
        "period_warn_hours": float(s.period_warn_hours) if s.period_warn_hours else None,
        "ot_block_hours": float(s.ot_block_hours) if s.ot_block_hours else None,
        "notify_employee": s.notify_employee, "notify_specialist": s.notify_specialist,
        "scope_type": s.scope_type,
        "scope_values": json.loads(s.scope_values) if s.scope_values else [],
        "status": s.status,
    } for s in rows]


@router.post("/compliances", status_code=201)
async def create_compliance(
    payload: ComplianceIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from decimal import Decimal

    row = ScheduleCompliance(
        name=payload.name, edit_window=payload.edit_window,
        edit_window_days=payload.edit_window_days,
        weekly_warn_hours=Decimal(str(payload.weekly_warn_hours)) if payload.weekly_warn_hours is not None else None,
        period_warn_hours=Decimal(str(payload.period_warn_hours)) if payload.period_warn_hours is not None else None,
        ot_block_hours=Decimal(str(payload.ot_block_hours)) if payload.ot_block_hours is not None else None,
        notify_employee=payload.notify_employee, notify_specialist=payload.notify_specialist,
        scope_type=payload.scope_type,
        scope_values=json.dumps(payload.scope_values) if payload.scope_values else None,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"排班合规规则「{row.name}」已创建。"}


@router.put("/compliances/{rule_id}")
async def update_compliance(
    rule_id: int, payload: ComplianceIn, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    _require_write(principal)
    from decimal import Decimal

    row = await db.get(ScheduleCompliance, rule_id)
    if row is None:
        raise NotFound("排班合规规则不存在")
    row.name = payload.name
    row.edit_window = payload.edit_window
    row.edit_window_days = payload.edit_window_days
    row.weekly_warn_hours = Decimal(str(payload.weekly_warn_hours)) if payload.weekly_warn_hours is not None else None
    row.period_warn_hours = Decimal(str(payload.period_warn_hours)) if payload.period_warn_hours is not None else None
    row.ot_block_hours = Decimal(str(payload.ot_block_hours)) if payload.ot_block_hours is not None else None
    row.notify_employee = payload.notify_employee
    row.notify_specialist = payload.notify_specialist
    row.scope_type = payload.scope_type
    row.scope_values = json.dumps(payload.scope_values) if payload.scope_values else None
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
async def create_exempt(payload: ExemptIn, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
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
    await db.commit()
    return {"id": row.id, "message": "考勤豁免已添加。"}


@router.delete("/exempts/{exempt_id}")
async def delete_exempt(exempt_id: int, db: DbSession, principal: CurrentPrincipal) -> dict:
    _require_write(principal)
    row = await db.get(AttendanceExempt, exempt_id)
    if row is None:
        raise NotFound("考勤豁免记录不存在")
    await db.delete(row)
    await db.commit()
    return {"message": "考勤豁免已移除。"}
