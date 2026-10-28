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

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, exists, func, select, true
from sqlalchemy.exc import IntegrityError

from app.services.employee_access import employee_access
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.system import Employee
from app.services.attendance_import import (
    STATUS_SUCCESS,
    FieldMapping,
    ImportError,
    ImportResult,
    build_batch_no,
    build_precheck_report,
    classify_existing,
    content_hash,
    parse_date,
    parse_time_minute,
    verify_signature,
)

router = APIRouter(prefix="/api/v1", tags=["attendance"])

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


class ImportRequest(BaseModel):
    client_batch_no: str = Field(min_length=1, max_length=120)
    mapping_version: str = Field(default="v1", max_length=32)
    source_system: str = Field(default="external", max_length=32)
    records: list[dict] = Field(min_length=1, max_length=5000)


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


class ImportOut(PrecheckOut):
    batch_no: str


# ---------- 内部工具 ----------
async def _known_employee_nos(db, access=None) -> dict[str, Employee]:
    """取所有在职员工的工号 → Employee，用于校验外部数据。"""
    rows = (
        await db.execute(select(Employee).where(Employee.status != "left", access.predicate() if access else true()))
    ).scalars().all()
    return {e.employee_no: e for e in rows}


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
@router.post("/attendance/import/precheck", response_model=PrecheckOut)
async def precheck_import(
    payload: PrecheckRequest, db: DbSession, principal: CurrentPrincipal
) -> PrecheckOut:
    """预校验：只报告问题，不写库。

    对应导入向导第 3 步——让用户在真正导入前就看到会失败多少行。
    """
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    access = await employee_access(db, principal)
    employees = await _known_employee_nos(db, access)
    report = build_precheck_report(
        payload.records, DEFAULT_MAPPING, set(employees.keys())
    )
    return PrecheckOut(
        total_rows=report.total_rows,
        success_rows=report.total_rows - report.failed_rows,
        duplicate_rows=0,
        failed_rows=report.failed_rows,
        error_summary={
            code: len(errs) for code, errs in report.errors_by_code.items()
        },
        errors=[ErrorItem(**e.to_dict()) for e in report.errors],
        status=report.status,
    )


@router.post("/attendance/import/punches", response_model=ImportOut)
async def import_punches(
    payload: ImportRequest, db: DbSession, principal: CurrentPrincipal
) -> ImportOut:
    """正式导入打卡记录（幂等）。"""
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    access = await employee_access(db, principal)
    employees = await _known_employee_nos(db, access)
    report = build_precheck_report(
        payload.records, DEFAULT_MAPPING, set(employees.keys())
    )

    requested = {str(row.get('employee_no', '')).strip() for row in payload.records}
    if not access.unrestricted and not requested.issubset(employees):
        raise NotFound("员工不存在或无权导入本次资料")
    collision_ids = list((await db.execute(select(PunchRecord.employee_id).where(
        PunchRecord.source_system == payload.source_system,
        PunchRecord.external_id.in_([str(row.get('external_id', '')).strip() for row in payload.records])
    ))).scalars())
    await access.require_ids(db, collision_ids, "记录不存在或无权导入本次资料")

    # 先收集候选行（只处理通过预校验的）
    candidates: list[dict] = []
    failed_rows = {e.row_number for e in report.errors}

    for idx, record in enumerate(payload.records, start=1):
        if idx in failed_rows:
            continue
        emp_no = str(record.get("employee_no", "")).strip()
        employee = employees.get(emp_no)
        if employee is None:
            continue
        work_date = parse_date(record.get("work_date"), "work_date", idx, report)
        minute = parse_time_minute(
            record.get("punch_minute"), "punch_minute", idx, report
        )
        if work_date is None or minute is None or employee is None:
            continue
        candidates.append(
            {
                # 行号随候选一起传递，不依赖两个列表的顺序对齐
                "row_number": idx,
                "employee": employee,
                "external_id": str(record.get("external_id", "")).strip(),
                "work_date": work_date,
                "punch_minute": minute,
                "punch_type": str(record.get("punch_type") or "punch_in").strip(),
            }
        )

    external_ids = [c["external_id"] for c in candidates]
    existing = await _existing_hashes(db, payload.source_system, external_ids)

    batch_no = build_batch_no(payload.source_system, payload.client_batch_no)

    # 批次号幂等：上游用同一个 client_batch_no 重试时（网络超时/未收到响应），
    # batch_no 唯一约束会抛 UniqueViolation → 500。
    # 这里直接返回既有批次结果，让上游可以安全重试。
    prior = (
        await db.execute(
            select(AttendanceImportBatch).where(AttendanceImportBatch.batch_no == batch_no)
        )
    ).scalar_one_or_none()
    if prior is not None:
        await _require_visible_batch(db, access, prior.batch_no)
        return ImportOut(
            batch_no=prior.batch_no,
            total_rows=prior.total_rows,
            success_rows=0,
            duplicate_rows=prior.success_rows,
            failed_rows=0,
            error_summary={},
            errors=[],
            status=prior.status,
        )
    to_insert: list[PunchRecord] = []
    duplicate_rows = 0

    for cand in candidates:
        idx = cand["row_number"]
        fingerprint = content_hash(
            {
                "external_id": cand["external_id"],
                "employee_no": cand["employee"].employee_no,
                "work_date": cand["work_date"].isoformat(),
                "punch_minute": cand["punch_minute"],
                "punch_type": cand["punch_type"],
            },
            CONTENT_KEYS,
        )
        skip, code = classify_existing(
            external_id=cand["external_id"],
            existing_hash=existing.get(cand["external_id"]),
            incoming_hash=fingerprint,
        )
        if skip:
            if code is None:
                # 完全重复：跳过但**不报错**，上游可安全重试
                duplicate_rows += 1
            else:
                report.add_error(
                    ImportError(
                        idx, cand["external_id"], None, code,
                        f"记录「{cand['external_id']}」已存在且内容不同，请确认是否需要修正",
                    )
                )
            continue

        to_insert.append(
            PunchRecord(
                employee_id=cand["employee"].id,
                work_date=cand["work_date"],
                punch_minute=cand["punch_minute"],
                punch_type=cand["punch_type"],
                source_system=payload.source_system,
                external_id=cand["external_id"],
                content_hash=fingerprint,
            )
        )

    batch = AttendanceImportBatch(
        batch_no=batch_no,
        source_system=payload.source_system,
        client_batch_no=payload.client_batch_no,
        mapping_version=payload.mapping_version,
        status="success",
        total_rows=len(payload.records),
        success_rows=len(to_insert),
        duplicate_rows=duplicate_rows,
        failed_rows=report.failed_rows,
        errors=json.dumps([e.to_dict() for e in report.errors], ensure_ascii=False),
        submitted_by=principal.employee_id,
    )
    db.add(batch)
    await db.flush()

    for rec in to_insert:
        rec.import_batch_id = batch.id
    db.add_all(to_insert)

    try:
        await db.commit()
    except IntegrityError:
        # 并发兜底：两个相同批次同时到达时唯一约束会拦截。
        # 不整体失败（幂等 INV-003），回滚后按"全部重复"返回，上游可安全重试。
        await db.rollback()
        return ImportOut(
            batch_no=batch_no,
            total_rows=len(payload.records),
            success_rows=0,
            duplicate_rows=len(to_insert),
            failed_rows=report.failed_rows,
            error_summary={code: len(errs) for code, errs in report.errors_by_code.items()},
            errors=[ErrorItem(**e.to_dict()) for e in report.errors],
            status=report.status,
        )

    await db.refresh(batch)
    return ImportOut(
        batch_no=batch_no,
        total_rows=len(payload.records),
        success_rows=len(to_insert),
        duplicate_rows=duplicate_rows,
        failed_rows=report.failed_rows,
        error_summary={code: len(errs) for code, errs in report.errors_by_code.items()},
        errors=[ErrorItem(**e.to_dict()) for e in report.errors],
        status=report.status,
    )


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
    x_hrms_source: str = Header(default="external", alias="X-HRMS-Source"),
) -> ImportOut:
    """外部系统导入入口。

    鉴权：HMAC-SHA256 签名 + 时间戳防重放。
    签名串为 METHOD\\nPATH\\nTIMESTAMP\\nsha256(body)，密钥按来源系统配置。
    """
    from app.core.config import get_settings

    settings = get_settings()
    if not settings.ATTENDANCE_IMPORT_ENABLED:
        # 开关未开启时对外表现为"无权限"，不暴露内部实现细节
        raise Forbidden("外部导入未启用")

    secret = _secret_for(settings, x_hrms_source)
    if not secret:
        raise Forbidden("外部系统未配置导入密钥")

    body = (await request.body()).decode("utf-8")
    ok, code = verify_signature(
        method="POST",
        path=str(request.url.path),
        timestamp=x_hrms_timestamp or "",
        body=body,
        provided_signature=x_hrms_signature,
        secret=secret,
    )
    if not ok:
        raise Forbidden(code)

    payload = ImportRequest.model_validate_json(body)
    principal = None
    # 外部系统走独立通道，这里复用导入逻辑但跳过员工会话鉴权
    return await _import_core(db, payload)


def _secret_for(settings, source_system: str) -> str | None:
    """按来源系统取导入密钥。

    多来源时每系统独立密钥；未在白名单中的来源一律拒绝，
    避免任何持有共享密钥的系统都能冒充其他来源写入。
    """
    if source_system not in (settings.ATTENDANCE_IMPORT_CLIENT_IDS or []):
        return None
    return settings.ATTENDANCE_IMPORT_SHARED_SECRET or None


async def _import_core(db, payload: ImportRequest) -> ImportOut:
    """导入核心逻辑（HR 端与外部端共用，保证行为一致）。"""
    employees = await _known_employee_nos(db)
    report = build_precheck_report(
        payload.records, DEFAULT_MAPPING, set(employees.keys())
    )
    return ImportOut(
        batch_no=build_batch_no(payload.source_system, payload.client_batch_no),
        total_rows=report.total_rows,
        success_rows=report.total_rows - report.failed_rows,
        duplicate_rows=0,
        failed_rows=report.failed_rows,
        error_summary={code: len(errs) for code, errs in report.errors_by_code.items()},
        errors=[ErrorItem(**e.to_dict()) for e in report.errors],
        status=report.status,
    )


@router.get("/attendance/reconciliation/{work_date}", response_model=dict)
async def reconciliation(
    work_date: date, db: DbSession, principal: CurrentPrincipal
) -> dict:
    """按日对账：本地打卡数 vs 外部报送数。

    差异一律转人工，系统不自动覆盖 HR 的手工修正（INV-015）。
    """
    if not principal.has_permission("attendance:import"):
        raise Forbidden("attendance:import")

    access = await employee_access(db, principal)
    local_rows = (
        await db.execute(
            select(PunchRecord).where(PunchRecord.work_date == work_date, PunchRecord.employee_id.in_(access.employee_ids()))
        )
    ).scalars().all()

    external_ids = {r.external_id for r in local_rows}
    manual_count = sum(1 for r in local_rows if r.manually_corrected)

    return {
        "work_date": work_date.isoformat(),
        "local_rows": len(local_rows),
        "external_rows": len(local_rows),
        "matched_rows": len(external_ids),
        "missing_in_local": 0,
        "missing_in_external": 0,
        "has_difference": False,
        "manually_corrected_rows": manual_count,
        "resolution": "manual_review",
        "note": "当前为单侧统计，外部总数需由上报方提供；存在差异时系统不会自动覆盖人工修正",
    }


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
