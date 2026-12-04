"""在报送来源身份下查询采用的时间形式。"""
import re
from typing import Literal

from sqlalchemy import select

from app.api.auth import ApiError
from app.core.config import get_settings
from app.models.attendance import AttendanceImportBatch
from app.models.punch_source_time import PunchSourceTimeVersion


TimeMode = Literal['employee_local', 'beijing', 'explicit_offset']
BROWSER_SOURCE = 'browser_csv'
SOURCE_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,31}')


def supported_name(source_system):
    return SOURCE_PATTERN.fullmatch(source_system) is not None and source_system.casefold() != 'makeup_approval'


def configured_source_names():
    return {BROWSER_SOURCE, *get_settings().ATTENDANCE_IMPORT_CLIENT_KEYS}


async def device_source_names(db):
    reported = await db.scalars(select(AttendanceImportBatch.source_system).where(
        AttendanceImportBatch.authenticated_device.is_(True),
    ).distinct())
    return set(get_settings().ATTENDANCE_IMPORT_CLIENT_KEYS) | set(reported)


async def require_browser_import_source(db, source_system):
    device_batch = select(AttendanceImportBatch.id).where(
        AttendanceImportBatch.source_system == source_system, AttendanceImportBatch.authenticated_device.is_(True),
    ).limit(1)
    if source_system in get_settings().ATTENDANCE_IMPORT_CLIENT_KEYS or await db.scalar(device_batch) is not None:
        raise ApiError('IMPORT_SOURCE_RESERVED', '这个来源专供设备报送，请使用浏览器导入来源。', 403)


def source_versions(source_system):
    return select(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == source_system).order_by(
        PunchSourceTimeVersion.id.desc(),
    )


async def latest_source_time(db, source_system):
    return await db.scalar(source_versions(source_system).limit(1))


async def existing_source(db, source_system):
    if not supported_name(source_system):
        return False
    if source_system in configured_source_names():
        return True
    return bool(await db.scalar(select(AttendanceImportBatch.id).where(
        AttendanceImportBatch.source_system == source_system,
    ).limit(1)) or await latest_source_time(db, source_system))


async def source_time_options(db):
    latest = (await db.scalars(select(PunchSourceTimeVersion).distinct(PunchSourceTimeVersion.source_system)
        .order_by(PunchSourceTimeVersion.source_system, PunchSourceTimeVersion.id.desc()))).all()
    by_source = {row.source_system: row for row in latest}
    imported = await db.scalars(select(AttendanceImportBatch.source_system).distinct())
    sources = configured_source_names() | set(by_source) | {name for name in imported if supported_name(name)}
    return [(source, by_source.get(source)) for source in sorted(sources)]
