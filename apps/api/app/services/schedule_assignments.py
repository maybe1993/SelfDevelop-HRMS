"""手工排班与审批生效共用这一组检查和写入，在调用方事务中处理。"""
from datetime import date

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.api.deps import NotFound
from app.models.attendance import AttendanceShift, ShiftSchedule


class AssignItem(BaseModel):
    employee_id: int
    work_date: date
    shift_id: int


async def save_assignments(db, items, *, approval_instance=None):
    source = "approval" if approval_instance is not None else "manual"
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    from app.services.attendance_locks import protect
    for item in items:
        await protect(db, [item.employee_id], item.work_date, item.work_date, neighbors=True)
    shift_ids = {i.shift_id for i in items}
    shifts = (await db.execute(
        select(AttendanceShift).where(AttendanceShift.id.in_(shift_ids))
    )).scalars().all()
    valid_shift_ids = {s.id for s in shifts}
    bad = [i.shift_id for i in items if i.shift_id not in valid_shift_ids]
    if bad:
        raise NotFound(f"存在无效的班次 id：{sorted(set(bad))}")

    from app.services.shift_definition import require_assignable
    try:
        require_assignable(shifts)
    except ValueError as exc:
        raise NotFound(str(exc))

    # 同请求内同员工同日期多个班次 = 冲突
    seen: dict[tuple[int, date], int] = {}
    for it in items:
        key = (it.employee_id, it.work_date)
        if key in seen and seen[key] != it.shift_id:
            raise NotFound(
                f"员工 {it.employee_id} 在 {it.work_date} 被排了多个班次，请检查"
            )
        seen[key] = it.shift_id

    unchanged = set()
    if approval_instance is None:
        from app.services.schedule_changes import guard_direct_changes
        unchanged = await guard_direct_changes(db, seen)
    from app.services.employment_cutoffs import require_schedule_dates
    try:
        await require_schedule_dates(db, seen)
    except ValueError as exc:
        from app.api.auth import ApiError
        raise ApiError('SCHEDULE_EMPLOYMENT_DATES', str(exc), status=409) from None
    from app.services.schedule_edit_window import check as check_edit_window
    await check_edit_window(db, [(it.employee_id, it.work_date) for it in items])
    from app.services.schedule_overlap import check
    await check(db, {(it.employee_id, it.work_date): it.shift_id for it in items})
    from app.services.schedule_calendar import check as check_calendar
    await check_calendar(db, seen)

    for it in items:
        if (it.employee_id, it.work_date) in unchanged:
            continue
        stmt = pg_insert(ShiftSchedule).values(
            employee_id=it.employee_id, work_date=it.work_date,
            shift_id=it.shift_id, source=source,
        ).on_conflict_do_update(
            index_elements=["employee_id", "work_date"],
            set_={"shift_id": pg_insert(ShiftSchedule).excluded.shift_id,
                  "source": source, "updated_at": func.now()},
        )
        await db.execute(stmt)
    from app.services.schedule_week import saved_warnings
    warnings=await saved_warnings(db,[(i.employee_id,i.work_date) for i in items])
    from app.services.schedule_period import saved_warnings as period_saved_warnings
    period_warnings=await period_saved_warnings(db,[(i.employee_id,i.work_date) for i in items])
    return warnings, period_warnings
