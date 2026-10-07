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

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.api.scheduling import _split_by_break, _to_shift, ShiftCreate
from app.models.attendance import (
    AttendanceShift,
    DailyAttendance,
    HolidayCalendar,
    LeaveRecord,
    LeaveType,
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

LEAVE_TYPES: dict[str, str] = {
    "sick": "病假", "personal": "事假", "annual": "年假",
    "marriage": "婚假", "maternity": "产假", "paternity": "陪产假",
    "bereavement": "丧假", "injury": "工伤假",
}


# ---------- 排班计划 ----------
class AssignItem(BaseModel):
    employee_id: int
    work_date: date
    shift_id: int


class AssignRequest(BaseModel):
    items: list[AssignItem] = Field(min_length=1, max_length=1000)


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
    conds = [ShiftSchedule.work_date >= start_date, ShiftSchedule.work_date <= end_date]
    if employee_id is not None:
        conds.append(ShiftSchedule.employee_id == employee_id)
    rows = (await db.execute(
        select(ShiftSchedule).where(*conds).order_by(ShiftSchedule.work_date)
    )).scalars().all()
    shift_rows = (await db.execute(select(AttendanceShift))).scalars().all()
    shift_map = {s.id: s for s in shift_rows}
    return {
        "items": [{
            "employee_id": r.employee_id,
            "work_date": r.work_date.isoformat(),
            "shift_id": r.shift_id,
            "shift_code": shift_map[r.shift_id].code if r.shift_id in shift_map else None,
            "shift_name": shift_map[r.shift_id].name if r.shift_id in shift_map else None,
            "source": r.source,
        } for r in rows],
    }


@router.post("/attendance/schedule/assign")
async def assign_schedule(
    payload: AssignRequest, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """手工排班（覆盖写：同员工同日期以新班次为准）。冲突班次校验。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")

    shift_ids = {i.shift_id for i in payload.items}
    shifts = (await db.execute(
        select(AttendanceShift).where(AttendanceShift.id.in_(shift_ids))
    )).scalars().all()
    valid_shift_ids = {s.id for s in shifts}
    bad = [i.shift_id for i in payload.items if i.shift_id not in valid_shift_ids]
    if bad:
        raise NotFound(f"存在无效的班次 id：{sorted(set(bad))}")

    # 同请求内同员工同日期多个班次 = 冲突
    seen: dict[tuple[int, date], int] = {}
    for it in payload.items:
        key = (it.employee_id, it.work_date)
        if key in seen and seen[key] != it.shift_id:
            raise NotFound(
                f"员工 {it.employee_id} 在 {it.work_date} 被排了多个班次，请检查"
            )
        seen[key] = it.shift_id

    for it in payload.items:
        stmt = pg_insert(ShiftSchedule).values(
            employee_id=it.employee_id, work_date=it.work_date,
            shift_id=it.shift_id, source="manual",
        ).on_conflict_do_update(
            index_elements=["employee_id", "work_date"],
            set_={"shift_id": pg_insert(ShiftSchedule).excluded.shift_id,
                  "source": "manual"},
        )
        await db.execute(stmt)
    await db.commit()
    return {"count": len(payload.items), "message": f"已保存 {len(payload.items)} 条排班"}


@router.post("/attendance/schedule/cycle")
async def cycle_schedule(
    payload: CycleRequest, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """倒班循环排班：如「做一休一」pattern=[早班,null]；「做六休一」pattern=[早×6,null]。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    if payload.end_date < payload.anchor_date:
        raise NotFound("结束日期不能早于起始日")
    if (payload.end_date - payload.anchor_date).days > 370:
        raise NotFound("单次循环排班最长 370 天，请分段排")

    shift_ids = {s for s in payload.pattern if s is not None}
    shifts = (await db.execute(
        select(AttendanceShift).where(AttendanceShift.id.in_(shift_ids or {-1}))
    )).scalars().all()
    if len(shifts) != len(shift_ids):
        raise NotFound("pattern 里存在无效的班次 id")

    pattern_len = len(payload.pattern)
    count = 0
    for emp_id in payload.employee_ids:
        day = payload.anchor_date
        offset = 0
        while day <= payload.end_date:
            shift_id = payload.pattern[offset % pattern_len]
            if shift_id is not None:
                stmt = pg_insert(ShiftSchedule).values(
                    employee_id=emp_id, work_date=day,
                    shift_id=shift_id, source="cycle",
                ).on_conflict_do_update(
                    index_elements=["employee_id", "work_date"],
                    set_={"shift_id": pg_insert(ShiftSchedule).excluded.shift_id,
                          "source": "cycle"},
                )
                await db.execute(stmt)
                count += 1
            day = date.fromordinal(day.toordinal() + 1)
            offset += 1
    await db.commit()
    return {"count": count, "message": f"循环排班完成，共生成 {count} 条排班"}


@router.delete("/attendance/schedule")
async def clear_schedule(
    db: DbSession,
    principal: CurrentPrincipal,
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: int | None = Query(default=None),
) -> dict:
    """清空区间排班（重排前清理）。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    conds = [ShiftSchedule.work_date >= start_date, ShiftSchedule.work_date <= end_date]
    if employee_id is not None:
        conds.append(ShiftSchedule.employee_id == employee_id)
    result = await db.execute(delete(ShiftSchedule).where(*conds))
    await db.commit()
    return {"deleted": result.rowcount or 0, "message": f"已清除 {result.rowcount or 0} 条排班"}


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
    payload: HolidayBulkRequest, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """批量维护节假日/调休（覆盖写）。kind=holiday 假日 / workday 调休补班。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    for item in payload.items:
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
    await db.commit()
    return {"count": len(payload.items), "message": f"已保存 {len(payload.items)} 条节假日/调休"}


# ---------- 请假 ----------
class LeaveItem(BaseModel):
    employee_id: int
    leave_type: str = Field(pattern="^(sick|personal|annual|marriage|maternity|paternity|bereavement|injury)$")
    start_date: date
    end_date: date
    # 半天假：上午 0-720 / 下午 720-1440；全天 0-1440
    start_minute: int = Field(default=0, ge=0, le=1440)
    end_minute: int = Field(default=1440, ge=0, le=1440)
    leave_days: float = Field(default=1.0, ge=0.5, le=366)
    reason: str | None = Field(default=None, max_length=500)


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
    conds = []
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
        stmt.order_by(LeaveRecord.start_date.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    emp_ids = {r.employee_id for r in rows}
    name_map: dict[int, str] = {}
    if emp_ids:
        from app.models.system import Employee
        for e in (await db.execute(
            select(Employee).where(Employee.id.in_(emp_ids))
        )).scalars().all():
            name_map[e.id] = e.name
    return {
        "total": total,
        "items": [{
            "id": r.id, "employee_id": r.employee_id,
            "employee_name": name_map.get(r.employee_id),
            "leave_type": r.leave_type,
            "leave_type_label": LEAVE_TYPES.get(r.leave_type, r.leave_type),
            "start_date": r.start_date.isoformat(), "end_date": r.end_date.isoformat(),
            "leave_days": float(r.leave_days), "reason": r.reason,
            "status": r.status,
        } for r in rows],
    }


@router.post("/attendance/leaves", status_code=201)
async def create_leave(
    payload: LeaveItem, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """HR 代录请假（默认 approved 生效；pending 不参与考勤计算）。"""
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")
    if payload.end_date < payload.start_date:
        raise NotFound("结束日期不能早于开始日期")
    if payload.end_minute <= payload.start_minute:
        raise NotFound("请假时段无效：结束时间必须晚于开始时间")
    from app.models.system import Employee
    emp = await db.get(Employee, payload.employee_id)
    if emp is None:
        raise NotFound("员工不存在")

    # W12 用户反馈⑪：按假期类型的规则校验
    lt = (await db.execute(
        select(LeaveType).where(LeaveType.key == payload.leave_type)
    )).scalar_one_or_none()
    if lt is not None:
        if lt.status != "active":
            raise NotFound(f"假期类型「{lt.name}」已停用，不能新增请假")
        if lt.gender_limit != "none":
            from app.models.hr import PersonnelProfile
            profile = (await db.execute(
                select(PersonnelProfile).where(PersonnelProfile.employee_id == emp.id)
            )).scalar_one_or_none()
            emp_gender = (profile.gender or "").strip().lower() if profile else ""
            # gender 值兼容 male/m/男
            gender_norm = {"male": "male", "m": "male", "男": "male",
                           "female": "female", "f": "female", "女": "female"}.get(emp_gender)
            if gender_norm and gender_norm != lt.gender_limit:
                gname = "男性" if lt.gender_limit == "male" else "女性"
                raise NotFound(f"「{lt.name}」仅限{gname}员工申请")
        if lt.max_continuous_days and payload.leave_days > float(lt.max_continuous_days):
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

    from decimal import Decimal
    row = LeaveRecord(
        employee_id=payload.employee_id, leave_type=payload.leave_type,
        start_date=payload.start_date, end_date=payload.end_date,
        start_minute=payload.start_minute, end_minute=payload.end_minute,
        leave_days=Decimal(str(payload.leave_days)),
        reason=payload.reason, status="approved",
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"已录入 {emp.name} 的{LEAVE_TYPES.get(payload.leave_type)}记录"}


@router.patch("/attendance/leaves/{leave_id}")
async def update_leave_status(
    leave_id: int,
    payload: dict,
    db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """审批/撤销请假。approved 生效参与考勤；cancelled/rejected 不参与。"""
    if not principal.has_permission("leave:write"):
        raise Forbidden("leave:write")
    row = await db.get(LeaveRecord, leave_id)
    if row is None:
        raise NotFound("请假记录不存在")
    status = payload.get("status")
    if status not in ("approved", "rejected", "cancelled"):
        raise NotFound("状态只允许 approved/rejected/cancelled")
    row.status = status
    await db.commit()
    return {"id": row.id, "status": row.status, "message": "请假状态已更新"}


# ---------- W11：假期类型配置（用户反馈⑨ 假期灵活设置） ----------

class LeaveTypeCreate(BaseModel):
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
            "unit": r.unit,
            "annual_quota": str(r.annual_quota) if r.annual_quota is not None else None,
            "quota_mode": r.quota_mode, "allow_half_day": r.allow_half_day,
            "gender_limit": r.gender_limit,
            "min_unit": r.min_unit,
            "max_continuous_days": float(r.max_continuous_days or 0),
            "advance_notice_days": r.advance_notice_days,
            "require_proof": r.require_proof,
            "remark": r.remark, "status": r.status,
        }
        for r in rows
    ]


@router.post("/attendance/leave-types", status_code=201, response_model=dict)
async def create_leave_type(
    payload: LeaveTypeCreate, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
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
        remark=payload.remark,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "message": f"假期类型「{row.name}」已创建。"}


@router.put("/attendance/leave-types/{type_id}", response_model=dict)
async def update_leave_type(
    type_id: int, payload: LeaveTypeCreate, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """修改假期类型（名称/计薪/额度/单位/规则等）。编码不可改（被请假记录引用）。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    row = await db.get(LeaveType, type_id)
    if row is None:
        raise NotFound("假期类型不存在")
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
    row.remark = payload.remark
    await db.commit()
    return {"id": row.id, "message": f"假期类型「{row.name}」已保存。"}


@router.delete("/attendance/leave-types/{type_id}", response_model=dict)
async def delete_leave_type(
    type_id: int, db: DbSession, principal: CurrentPrincipal,
) -> dict:
    """停用假期类型。已有请假记录引用时只能停用，不能物理删除。"""
    if not principal.has_permission("attendance:write"):
        raise Forbidden("attendance:write")
    row = await db.get(LeaveType, type_id)
    if row is None:
        raise NotFound("假期类型不存在")
    in_use = (
        await db.execute(
            select(func.count(LeaveRecord.id)).where(LeaveRecord.leave_type == row.key)
        )
    ).scalar_one()
    if in_use:
        row.status = "disabled"
        await db.commit()
        return {
            "id": row.id,
            "message": f"假期类型「{row.name}」有 {in_use} 条请假记录引用，已停用而非删除。",
        }
    await db.delete(row)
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


async def load_approved_leave_minutes(
    db: DbSession, start: date, end: date,
) -> dict[tuple[int, date], int]:
    """(员工, 日期) → 当日已批准请假分钟数（与班次重叠部分由调用方按需扣）。"""
    rows = (await db.execute(
        select(LeaveRecord).where(
            LeaveRecord.status == "approved",
            LeaveRecord.start_date <= end,
            LeaveRecord.end_date >= start,
        )
    )).scalars().all()
    out: dict[tuple[int, date], int] = {}
    day = start
    while day <= end:
        for r in rows:
            if r.start_date <= day <= r.end_date:
                out[(r.employee_id, day)] = r.end_minute - r.start_minute
        day = date.fromordinal(day.toordinal() + 1)
    return out
