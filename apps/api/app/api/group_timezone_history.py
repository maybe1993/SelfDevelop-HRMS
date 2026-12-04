"""考勤管理员登记及查询员工时区生效记录。"""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select

from app.api.attendance_settings import _recheck_settings_write, _require_read, _require_write
from app.api.deps import CurrentPrincipal, DbSession
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.services.employee_access import employee_access
from app.services.group_timezone_history import stage_timezone_records, timezone_record_for_schedule

router = APIRouter(prefix='/api/v1/attendance/settings', tags=['attendance-settings'])


class GroupTimezoneHistoryInput(BaseModel):
    model_config = {'extra': 'forbid'}
    group_id: StrictInt = Field(gt=0)
    employee_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(min_length=1, max_length=200)
    effective_date: date
    expected_timezone: str = Field(min_length=1, max_length=32)


def record_view(row):
    return {
        'id': row.id, 'employee_id': row.employee_id, 'group_id': row.group_id,
        'group_name': row.group_name, 'timezone': row.timezone, 'effective_date': row.effective_date.isoformat(),
    }


@router.get('/group-timezone-effective')
async def group_timezone_history(db: DbSession, principal: CurrentPrincipal, employee_id: int = Query(gt=0),
                                 schedule_date: date | None = None, limit: int = Query(100, ge=1, le=200),
                                 offset: int = Query(0, ge=0)):
    _require_read(principal)
    await (await employee_access(db, principal)).require_ids(db, [employee_id])
    model = AttendanceGroupTimezoneHistory
    rows = (await db.scalars(select(model).where(model.employee_id == employee_id)
        .order_by(model.effective_date.desc()).offset(offset).limit(limit+1))).all()
    effective = await timezone_record_for_schedule(db, employee_id, schedule_date) if schedule_date else None
    return {'items': [record_view(row) for row in rows[:limit]], 'has_more': len(rows) > limit,
            'effective': record_view(effective) if effective else None}


@router.post('/group-timezone-effective', status_code=201)
async def save_group_timezone_history(payload: GroupTimezoneHistoryInput, request: Request, response: Response,
                                      db: DbSession, principal: CurrentPrincipal):
    _require_write(principal)
    rows, group = await stage_timezone_records(db, request, principal, payload.group_id, payload.employee_ids,
                                              payload.effective_date, payload.expected_timezone)
    await _recheck_settings_write(request, db, principal, original_scope=group)
    await (await employee_access(db, principal)).require_ids(db, payload.employee_ids)
    unchanged = group is None
    result = {'items': [record_view(row) for row in rows], 'unchanged': unchanged,
              'message': '这些时区生效记录已保存。' if unchanged else '时区生效记录已保存。'}
    await db.commit()
    if unchanged:
        response.status_code = 200
    return result
