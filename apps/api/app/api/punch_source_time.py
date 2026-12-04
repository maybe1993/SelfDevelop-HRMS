"""考勤管理员设置打卡来源报送时间采用的形式。"""
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.attendance import _recheck_browser_import
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.punch_source_time import PunchSourceTimeVersion
from app.services.attendance_freshness import lock_sources
from app.services.employee_access import employee_access
from app.services.punch_source_time import (
    BROWSER_SOURCE, TimeMode, device_source_names, existing_source, latest_source_time, source_time_options,
    source_versions, supported_name,
)


router = APIRouter(prefix='/api/v1/attendance/import/source-time-settings', tags=['attendance'])
IMPORT_PERMISSION = 'attendance:import'


class SourceTimeInput(BaseModel):
    time_mode: TimeMode
    expected_version_id: int | None = Field(strict=True, gt=0)


async def import_access(db, principal):
    if not principal.has_permission(IMPORT_PERMISSION):
        raise Forbidden(IMPORT_PERMISSION)
    return await employee_access(db, principal)


async def require_company(db, principal):
    if not (await import_access(db, principal)).unrestricted:
        raise Forbidden(IMPORT_PERMISSION, '只有负责全公司考勤的考勤管理员可以设置打卡来源时间。')


async def require_source(db, source_system):
    if not await existing_source(db, source_system):
        raise NotFound('未找到这个打卡来源，请核对已配置或曾使用的来源名称。')


def version_view(row):
    return dict(id=row.id, source_system=row.source_system, time_mode=row.time_mode,
                created_at=row.created_at.isoformat(), created_by_user_id=row.created_by_user_id)


@router.get('')
async def list_source_time_settings(db: DbSession, principal: CurrentPrincipal):
    access = await import_access(db, principal)
    options = (await source_time_options(db) if access.unrestricted
               else [(BROWSER_SOURCE, await latest_source_time(db, BROWSER_SOURCE))])
    signed_sources = await device_source_names(db)
    return dict(items=[dict(source_system=source, current_version_id=row.id if row else None,
                           time_mode=row.time_mode if row else None,
                           browser_import_allowed=source not in signed_sources,
                           updated_at=row.created_at.isoformat() if row else None) for source, row in options],
                can_manage=access.unrestricted)


@router.get('/{source_system}/versions')
async def list_source_time_versions(source_system: str, db: DbSession, principal: CurrentPrincipal):
    await require_company(db, principal)
    await require_source(db, source_system)
    rows = await db.scalars(source_versions(source_system))
    return dict(items=[version_view(row) for row in rows])


@router.post('/{source_system}/versions', status_code=201)
async def create_source_time_version(source_system: str, payload: SourceTimeInput, request: Request,
                                     db: DbSession, principal: CurrentPrincipal):
    await require_company(db, principal)
    if not supported_name(source_system):
        raise ApiError('SOURCE_TIME_INVALID_SOURCE', '请输入有效的打卡来源名称，系统补卡来源由系统管理。', 422)
    # 和正式打卡导入共用顺序，等待后重新核对账号和人员范围。
    await lock_sources(db)
    await _recheck_browser_import(request, db, principal, [])
    await require_company(db, principal)
    current = await latest_source_time(db, source_system)
    if payload.expected_version_id != (current.id if current else None):
        raise ApiError('SOURCE_TIME_VERSION_CHANGED', '这个来源的时间设置已变化，请刷新后重新核对。', 409)
    row = PunchSourceTimeVersion(source_system=source_system, time_mode=payload.time_mode,
                                 created_by_user_id=principal.user_id)
    db.add(row)
    await db.flush()
    result = version_view(row)
    await db.commit()
    return result
