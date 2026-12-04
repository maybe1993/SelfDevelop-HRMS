"""考勤导入 API。

对应 docs/design/attendance-and-import-api.md §4。

两类调用方，鉴权方式不同：
1. **HR 用户**（浏览器导入向导）：走员工登录会话 + 功能权限 attendance:import
2. **外部系统**（第三方 App/打卡机）：走 HMAC 签名 + 时间戳，不依赖员工账号

易用性约定：
- 预校验与正式导入返回**完全相同**的结构，前端可复用渲染逻辑
- 错误带 row_number / field / code，外部系统可直接据此定位修正
- 重复上报返回 success/duplicate 而不是报错，允许上游安全重试
"""
from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import and_, exists, func, select, text, true
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.config import get_settings
from app.core.login_access import current_login
from app.api.auth import ApiError
from app.services.punch_import import check_import_scope, persist_import, prepare_batch_times
from app.services.punch_source_time import require_browser_import_source
from app.services.punch_reconciliation import MAX_ROWS, compare_report, local_report
from app.services.external_import_auth import verify_external
from app.services.employee_access import employee_access
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.system import Employee, User
from app.services.attendance_import import (
    STATUS_SUCCESS,
    FieldMapping,
    ImportError,
    ImportResult,
    build_batch_no,
    classify_existing,
    content_hash,
    parse_date,
    parse_time_minute,
    verify_signature,
)

router = APIRouter(prefix="/api/v1", tags=["attendance"])


async def _recheck_browser_import(request, db, principal, employee_ids):
    """实际导入等待后核对整批；账号忙时回撤，不新增反序等待。"""
    await db.flush()
    try:
        await db.execute(text('LOCK TABLE "app_user" IN ROW SHARE MODE NOWAIT'))
        await db.execute(select(User.id).where(User.id == principal.user_id).with_for_update(nowait=True))
    except DBAPIError as exc:
        if getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        await db.rollback()
        raise ApiError('ACCOUNT_BUSY', '账号资料正在更新，请稍后重试，本批未保存', status=409) from None
    await current_login(request, db, lock=True)
    if not principal.has_permission('attendance:import'):
        raise Forbidden('attendance:import')
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    access = await employee_access(db, principal)
    await access.require_ids(db, employee_ids, '员工不存在或无权导入本次资料')

# 幂等指纹使用的字段（顺序无关，函数内部会排序）
CONTENT_KEYS = ("external_id", "employee_no", "work_date", "punch_minute", "punch_type")

# 预置映射（v1）。真实场景应存表并可由 HR 维护，此处保持契约可运行。
DEFAULT_MAPPING = FieldMapping(
    version="v1",
    mapping={
        "external_id": "external_id",
        "employee_no": "employee_no",
        "work_date": "work_date",
        "punch_minute": "punch_minute",
        "punch_type": "punch_type",
    },
    required_fields=("external_id", "employee_no", "work_date", "punch_minute"),
)


# ---------- Schemas ----------
class PrecheckRequest(BaseModel):
    records: list[dict] = Field(min_length=1, max_length=5000)
    source_system: str = Field(default='browser_csv', min_length=1, max_length=32)


class ImportRequest(BaseModel):
    client_batch_no: str = Field(min_length=1, max_length=120)
    mapping_version: str = Field(default="v1", max_length=32)
    source_system: str = Field(default="external", max_length=32)
    records: list[dict] = Field(min_length=1, max_length=5000)
    time_context_token: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class ReconciliationRequest(BaseModel):
    source_system: str = Field(min_length=1, max_length=32)
    records: list[dict] = Field(max_length=MAX_ROWS)


class ErrorItem(BaseModel):
    row_number: int
    external_id: str | None = None
    field: str | None = None
    code: str
    message: str
    retryable: bool = False


class PrecheckOut(BaseModel):
    total_rows: int
    success_rows: int
    duplicate_rows: int
    failed_rows: int
    error_summary: dict[str, int]
    errors: list[ErrorItem]
    status: str


class ImportPrecheckOut(PrecheckOut):
    time_context_token: str


class ImportOut(PrecheckOut):
    batch_no: str


# ---------- 内部工具 ----------
async def _existing_hashes(db, source_system: str, external_ids: list[str]) -> dict[str, str]:
    """批量取已存在记录的指纹，避免 N+1 查询。"""
    if not external_ids:
        return {}
    rows = (
        await db.execute(
            select(PunchRecord.external_id, PunchRecord.content_hash).where(
                PunchRecord.source_system == source_system,
                PunchRecord.external_id.in_(external_ids),
            )
        )
    ).all()
    return {r[0]: r[1] for r in rows}


# ---------- HR 端点（浏览器导入向导） ----------
@router.post("/attendance/import/precheck", response_model=ImportPrecheckOut)
async def precheck_import(
    payload: PrecheckRequest, db: DbSession, principal: CurrentPrincipal
) -> ImportPrecheckOut:
    """预校验：只报告问题，不写库。

    对应导入向导第 3 步——让用户在真正导入前就看到会失败多少行。
    """
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    await require_browser_import_source(db, payload.source_system)
    access = await employee_access(db, principal)
    employees, _ = await check_import_scope(db, payload.records, payload.source_system, access)
    report, _, _, token = await prepare_batch_times(db, payload.records, DEFAULT_MAPPING, employees, payload.source_system)
    return ImportPrecheckOut(
        total_rows=report.total_rows,
        success_rows=report.total_rows - report.failed_rows,
        duplicate_rows=0,
        failed_rows=report.failed_rows,
        error_summary={
            code: len(errs) for code, errs in report.errors_by_code.items()
        },
        errors=[ErrorItem(**e.to_dict()) for e in report.errors],
        status=report.status,
        time_context_token=token,
    )


@router.post("/attendance/import/punches", response_model=ImportOut)
async def import_punches(
    payload: ImportRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> ImportOut:
    """正式导入打卡记录（幂等）。"""
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    if payload.source_system in get_settings().ATTENDANCE_IMPORT_CLIENT_KEYS:
        raise ApiError('IMPORT_SOURCE_RESERVED', '这个来源专供设备报送，请使用浏览器导入来源。', 403)
    access = await employee_access(db, principal)

    async def before_commit(employee_ids):
        await _recheck_browser_import(request, db, principal, employee_ids)

    return ImportOut(**await persist_import(db,payload,DEFAULT_MAPPING,access=access,
        submitted_by=principal.employee_id,before_commit=before_commit))


@router.get("/attendance/import/batches/{batch_no}", response_model=dict)
async def get_batch_status(
    batch_no: str, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """批次状态查询（异步导入时供前端轮询）。"""
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    batch = (
        await db.execute(
            select(AttendanceImportBatch).where(AttendanceImportBatch.batch_no == batch_no)
        )
    ).scalar_one_or_none()
    access = await employee_access(db, principal)
    if batch is None or not (await db.execute(select(AttendanceImportBatch.id).where(AttendanceImportBatch.id == batch.id, _batch_scope(access)))).scalar_one_or_none():
        raise NotFound("导入批次不存在或无权访问")

    return {
        "batch_no": batch.batch_no,
        "status": batch.status,
        "progress": 100,
        "total_rows": batch.total_rows,
        "success_rows": batch.success_rows,
        "duplicate_rows": batch.duplicate_rows,
        "failed_rows": batch.failed_rows,
    }


@router.get("/attendance/import/batches", response_model=list[dict])
async def list_batches(
    db: DbSession, principal: CurrentPrincipal, limit: int = 20
) -> list[dict]:
    """导入批次历史——HR 需要能看到"上周那批考勤到底导进去没有"。"""
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    access = await employee_access(db, principal)
    rows = (
        await db.execute(
            select(AttendanceImportBatch).where(_batch_scope(access))
            .order_by(AttendanceImportBatch.created_at.desc())
            .limit(min(limit, 100))
        )
    ).scalars().all()
    return [
        {
            "batch_no": b.batch_no,
            "source_system": b.source_system,
            "status": b.status,
            "total_rows": b.total_rows,
            "success_rows": b.success_rows,
            "duplicate_rows": b.duplicate_rows,
            "failed_rows": b.failed_rows,
            "created_at": b.created_at.isoformat() if b.created_at else None,
        }
        for b in rows
    ]


# ---------- 外部系统端点（第三方 App / 打卡机） ----------
@router.post("/external/v1/attendance/import/punches", response_model=ImportOut)
async def external_import_punches(
    request: Request,
    db: DbSession,
    x_hrms_signature: str | None = Header(default=None, alias="X-HRMS-Signature"),
    x_hrms_timestamp: str | None = Header(default=None, alias="X-HRMS-Timestamp"),
    x_hrms_source: str | None = Header(default=None, alias="X-HRMS-Source"),
    x_hrms_key_id: str | None = Header(default=None, alias="X-HRMS-Key-Id"),
) -> ImportOut:
    settings=get_settings()
    if not settings.ATTENDANCE_IMPORT_ENABLED:
        raise ApiError('EXTERNAL_IMPORT_DISABLED','外部考勤导入尚未开启',403)
    if request.headers.get('cookie') or request.headers.get('origin') or request.headers.get('referer'):
        raise ApiError('EXTERNAL_AUTH_FAILED','设备报送不能混用浏览器登录或来源信息',403)
    if request.url.query:
        raise ApiError('IMPORT_INPUT_INVALID','报送参数请放在JSON正文中',422)
    raw=await request.body()
    if len(raw)>5*1024*1024:raise ApiError('IMPORT_TOO_LARGE','单次报送内容过大，请分批提交',413)
    secret=_secret_for(settings,x_hrms_source,x_hrms_key_id)
    if secret is None or not verify_external(source=x_hrms_source,key_id=x_hrms_key_id,timestamp=x_hrms_timestamp,
            signature=x_hrms_signature,body=raw,secret=secret,path=str(request.url.path)):
        raise ApiError('EXTERNAL_AUTH_FAILED','外部考勤身份校验未通过，请核对来源、密钥编号和时间',403)
    try:payload=ImportRequest.model_validate_json(raw)
    except ValidationError:
        raise ApiError('IMPORT_INPUT_INVALID','导入内容格式或必填项不正确，请按接口说明核对',422) from None
    if 'source_system' in payload.model_fields_set and payload.source_system!=x_hrms_source:
        raise ApiError('EXTERNAL_AUTH_FAILED','正文来源与已验证的报送身份不一致',403)
    payload.source_system=x_hrms_source
    return ImportOut(**await persist_import(db,payload,DEFAULT_MAPPING,authenticated_device=True))


@router.get("/attendance/reconciliation/{work_date}", response_model=dict)
async def reconciliation(
    work_date: date, db: DbSession, principal: CurrentPrincipal,
    source_system: str | None = Query(default=None, min_length=1, max_length=32),
) -> dict:
    """没有收到外部清单时只返回本地统计。"""
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")
    access = await employee_access(db, principal)
    return await local_report(db, access, work_date, source_system)


@router.post("/attendance/reconciliation/{work_date}", response_model=dict)
async def compare_reconciliation(
    work_date: date, payload: ReconciliationRequest, request: Request, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """由考勤管理员提供一份同来源、同日的完整清单，只比较记录。"""
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")
    source = payload.source_system.strip()
    if not source or source.casefold() == 'makeup_approval':
        raise ApiError('RECONCILIATION_INVALID_SOURCE', '请选择实际导入的来源，补卡审批由系统另行登记。', 422)
    access = await employee_access(db, principal)
    result = await compare_report(db, access, work_date, source, payload.records)
    await current_login(request, db)
    if await employee_access(db, principal) != access:
        raise ApiError('RECONCILIATION_SCOPE_CHANGED', '人员范围已变化，请刷新后按当前负责人员重新对账。', 409)
    return result


def _batch_scope(access):
    if access.unrestricted:
        return true()
    counted = select(func.count(PunchRecord.id)).where(
        PunchRecord.import_batch_id == AttendanceImportBatch.id).correlate(AttendanceImportBatch).scalar_subquery()
    foreign = exists(select(PunchRecord.id).where(
        PunchRecord.import_batch_id == AttendanceImportBatch.id,
        ~PunchRecord.employee_id.in_(access.employee_ids())))
    # 历史错误行及重复行没有完整员工关联，不向受限账号猜算整批统计。
    return and_(AttendanceImportBatch.failed_rows == 0, AttendanceImportBatch.duplicate_rows == 0,
                AttendanceImportBatch.total_rows == AttendanceImportBatch.success_rows,
                AttendanceImportBatch.success_rows > 0, counted == AttendanceImportBatch.success_rows, ~foreign)


async def _require_visible_batch(db, access, batch_no):
    row = (await db.execute(select(AttendanceImportBatch.id).where(
        AttendanceImportBatch.batch_no == batch_no, _batch_scope(access)))).scalar_one_or_none()
    if row is None:
        raise NotFound("导入批次不存在或无权访问")


def _secret_for(settings,source,key_id=None):
    value=getattr(settings,'ATTENDANCE_IMPORT_CLIENT_KEYS',{}).get(source,{}).get(key_id)
    return value.get_secret_value() if value is not None else None
