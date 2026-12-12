"""FastAPI 应用入口。

W0 工程基座：健康检查、结构化日志、请求追踪、异常处理。
不在此处引入任何业务逻辑。
"""
from __future__ import annotations

import time
import uuid
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.security import is_same_origin
from app.services.personnel_effect_clock import personnel_lifespan
from app.api.attendance import router as attendance_router
from app.api.punch_files import router as punch_file_router
from app.api.punch_source_time import router as punch_source_time_router
from app.api.attendance_settings import router as attendance_settings_router
from app.api.attendance_punch_tolerance import router as attendance_punch_tolerance_router
from app.api.group_timezone_history import router as group_timezone_history_router
from app.api.attendance_schedule import router as attendance_schedule_router
from app.api.scheduling import router as scheduling_router
from app.api.auth import ApiError, router as auth_router
from app.api.deps import Forbidden, NotFound, Unauthenticated
from app.api.flow import router as flow_router
from app.api.flow_handling import router as flow_handling_router
from app.api.contract_attachments import router as contract_attachments_router
from app.api.personnel_attachments import router as personnel_attachments_router
from app.api.secondments import router as secondments_router
from app.api.contract_reminders import router as contract_reminders_router
from app.api.hr import router as hr_router
from app.api.payroll import router as payroll_router
from app.api.insurance import router as insurance_router
from app.api.insurance_changes import router as insurance_changes_router
from app.api.supplemental_coverage import router as supplemental_coverage_router
from app.api.training import router as training_router
from app.api.training_learning import router as training_learning_router
from app.api.performance import router as performance_router
from app.api.employee import router as employee_router
from app.api.employee_reminders import router as employee_reminders_router
from app.api.rbac import router as rbac_router
from app.api.org import router as org_router
from app.api.piecework import router as piecework_router
from app.api.piecework_prices import router as piecework_prices_router

configure_logging()
logger = get_logger("hrms.api")

settings = get_settings()

app = FastAPI(
    lifespan=personnel_lifespan,
    title=settings.APP_NAME,
    version="0.1.0",
    docs_url="/api/docs" if not settings.is_production else None,
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def request_route(request: Request) -> str:
    return getattr(request.scope.get("route"), "path", "<unmatched>")


@app.middleware("http")
async def request_context(request: Request, call_next):
    """注入 request_id，记录耗时，输出结构化访问日志。"""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    request.state.request_id = request_id
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        duration = (time.perf_counter() - started) * 1000
        logger.exception(
            "请求处理失败",
            extra={
                "request_id": request_id,
                "path": request_route(request),
                "method": request.method,
                "duration_ms": round(duration, 2),
            },
        )
        raise

    duration = (time.perf_counter() - started) * 1000
    response.headers["X-Request-ID"] = request_id
    # 安全响应头
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"

    logger.info(
        "请求完成",
        extra={
            "request_id": request_id,
            "path": request_route(request),
            "method": request.method,
            "status_code": response.status_code,
            "duration_ms": round(duration, 2),
        },
    )
    return response


@app.middleware("http")
async def csrf_origin_guard(request: Request, call_next):
    """Origin/Referer 校验 + CSRF 双提交。

    安全要点：
    1. 只对非安全方法（POST/PUT/PATCH/DELETE）生效。
    2. Origin 校验必须用 urlsplit 分别比对 scheme/host/port，
       **禁止字符串前缀匹配**（否则 evil.com.attacker.com 可绕过）。
    3. 畸形 URL 一律拒绝（fail-closed）。
    4. 同源请求（Origin == 本站 scheme://host[:port]）天然放行：
       部署域名单独写在 CORS_ORIGINS 里容易遗漏（服务器实测踩坑：
       .env 只配了 localhost，导致 IP 访问时改密/登出全被 403）。
       同源判定与 CORS 不同源攻击的判定一致，不构成绕面。
       跨域白名单仍以 CORS_ORIGINS 为准。
    """
    if request.method in SAFE_METHODS:
        return await call_next(request)

    # 仅此精确设备入口使用独立签名认证，处理器仍须完成完整鉴权。
    if request.method == 'POST' and request.url.path == '/api/v1/external/v1/attendance/import/punches':
        return await call_next(request)

    # 登录接口必须豁免 CSRF：此时用户尚无会话，也就无从取得 csrf_token。
    # 该接口自身以用户名+口令+失败锁定作为防护，且不依赖 Cookie 状态。
    if request.url.path.endswith("/auth/login"):
        return await call_next(request)

    settings_ = get_settings()
    allowed = set(settings_.CORS_ORIGINS)

    origin = request.headers.get("Origin")
    if origin:
        try:
            parts = urlsplit(origin)
        except ValueError:
            return JSONResponse({"code": "CSRF_INVALID", "message": "请求来源无效"}, status_code=status.HTTP_403_FORBIDDEN)
        if not parts.scheme or not parts.netloc:
            return JSONResponse({"code": "CSRF_INVALID", "message": "请求来源无效"}, status_code=status.HTTP_403_FORBIDDEN)
        origin_key = f"{parts.scheme}://{parts.netloc}"

        # 同源放行：Origin 的 host[:port] 与请求 Host 头一致，即本站页面
        # 发出的请求（反向代理场景下 Host 头由 nginx 的 $host 透传）。
        if is_same_origin(origin, request.headers.get("host")):
            return await call_next(request)

        # 显式白名单放行（跨域部署场景）；未配置时退回仅同源策略
        if origin_key in allowed:
            return await call_next(request)
        # 带 Origin 且不同源的请求一律拒绝（fail-closed）：
        # 白名单为空时也拒绝，仅放行无 Origin 的服务端/脚本调用
        return JSONResponse({"code": "CSRF_FORBIDDEN", "message": "请求来源不被允许"}, status_code=status.HTTP_403_FORBIDDEN)

    # 双提交：header 中的 CSRF token 必须与 cookie 一致
    cookie_token = request.cookies.get("csrf_token")
    header_token = request.headers.get("X-CSRF-Token")
    if not cookie_token or not header_token or cookie_token != header_token:
        return JSONResponse(
            {"code": "CSRF_TOKEN_MISMATCH", "message": "CSRF 校验失败，请刷新页面后重试"},
            status_code=status.HTTP_403_FORBIDDEN,
        )
    return await call_next(request)


from app.core.login_access import LoginAccessError
from redis.exceptions import RedisError
from sqlalchemy.exc import TimeoutError as DatabasePoolTimeout

@app.exception_handler(LoginAccessError)
async def login_access_error(request: Request, exc: LoginAccessError):
    return JSONResponse({'code':exc.code,'message':exc.message},status_code=exc.status)

@app.exception_handler(DatabasePoolTimeout)
async def database_connection_busy(request: Request, exc: DatabasePoolTimeout):
    return JSONResponse(
        {'code': 'DATABASE_BUSY', 'message': '系统当前请求较多，请稍后重试。'},
        status_code=503,
        headers={'Retry-After': '2'},
    )


@app.exception_handler(RedisError)
async def login_cache_unavailable(request: Request, exc: RedisError):
    return JSONResponse({'code':'LOGIN_SERVICE_UNAVAILABLE','message':'登录服务暂时不可用，请稍后重试'},status_code=503)

@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: "ApiError"):
    """业务异常：返回真实 HTTP 状态码 + 可读文案。

    必须显式设置状态码，否则错误会以 HTTP 200 返回，
    客户端与监控无法区分成功/失败（服务器实测发现）。
    """
    return JSONResponse(
        status_code=exc.status,
        content={"code": exc.code, "message": exc.message},
    )


@app.exception_handler(Unauthenticated)
async def unauth_handler(request: Request, exc: Unauthenticated):
    """未登录：401。"""
    return JSONResponse(
        status_code=401, content={"code": "UNAUTHENTICATED", "message": exc.message}
    )


@app.exception_handler(Forbidden)
async def forbidden_handler(request: Request, exc: Forbidden):
    """功能权限不足：403。"""
    return JSONResponse(
        status_code=403,
        content={"code": "FORBIDDEN", "message": exc.message, "permission": exc.permission},
    )


@app.exception_handler(NotFound)
async def notfound_handler(request: Request, exc: NotFound):
    """资源不存在或无权访问：统一 404，避免泄露存在性（INV-041）。"""
    return JSONResponse(
        status_code=404, content={"code": "NOT_FOUND", "message": exc.message}
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    """把校验错误回填到具体字段，便于前端定位（见页面设计 §3.2）。"""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "code": "VALIDATION_ERROR",
            "message": "提交的数据有误，请检查标红字段",
            "errors": [
                {"field": ".".join(str(x) for x in e.get("loc", [])), "message": e.get("msg", "")}
                for e in exc.errors()
            ],
        },
    )


app.include_router(auth_router)
app.include_router(org_router)
app.include_router(attendance_router)
app.include_router(punch_file_router)
app.include_router(punch_source_time_router)
from app.api.rule_versions import router as rule_versions_router
app.include_router(rule_versions_router)
from app.api.public_outing_versions import router as public_outing_versions_router
app.include_router(public_outing_versions_router)
app.include_router(attendance_schedule_router)
app.include_router(attendance_settings_router)
app.include_router(attendance_punch_tolerance_router)
app.include_router(group_timezone_history_router)
app.include_router(scheduling_router)
app.include_router(hr_router)
app.include_router(contract_reminders_router)
app.include_router(contract_attachments_router)
app.include_router(personnel_attachments_router)
app.include_router(secondments_router)
app.include_router(payroll_router)
from app.api.payroll_bank import router as payroll_bank_router
app.include_router(payroll_bank_router)
from app.api.payroll_declaration import router as payroll_declaration_router
app.include_router(payroll_declaration_router)
from app.api.payroll_tax import router as payroll_tax_router
app.include_router(payroll_tax_router)
from app.api.payroll_reopen import router as payroll_reopen_router
app.include_router(payroll_reopen_router)
from app.api.sick_leave_pay import router as sick_leave_pay_router
app.include_router(sick_leave_pay_router)
app.include_router(insurance_router)
app.include_router(insurance_changes_router)
app.include_router(supplemental_coverage_router)
app.include_router(training_router)
app.include_router(training_learning_router)
app.include_router(performance_router)
app.include_router(employee_router)
app.include_router(employee_reminders_router)
app.include_router(rbac_router)
app.include_router(flow_router)
app.include_router(flow_handling_router)


@app.get("/healthz", tags=["system"])
async def healthz() -> dict[str, str]:
    """存活探针：进程可响应即可。"""
    return {"status": "ok"}


@app.get("/readyz", tags=["system"])
async def readyz() -> JSONResponse:
    """就绪探针：检查数据库与 Redis 可达性。"""
    checks: dict[str, str] = {}

    try:
        from app.core.db import check_database

        checks["database"] = await check_database()
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {type(exc).__name__}"

    try:
        from app.core.cache import check_redis

        checks["redis"] = await check_redis()
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"

    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "checks": checks},
    )


@app.get(f"{settings.API_PREFIX}/version", tags=["system"])
async def version() -> dict[str, str]:
    return {"name": settings.APP_NAME, "version": app.version, "env": settings.APP_ENV}
from app.api.day_policies import router as day_policies_router
app.include_router(day_policies_router)

from app.api.attendance_locks import router as attendance_locks_router
app.include_router(attendance_locks_router)
from app.api.attendance_period_review import manager as manage_period_reviews, own as own_period_reviews
app.include_router(manage_period_reviews)
app.include_router(own_period_reviews)

from app.api.schedule_overlap import router as schedule_overlap_router
app.include_router(schedule_overlap_router)
from app.api.schedule_change_versions import router as schedule_change_versions_router
from app.api.schedule_change_requests import router as schedule_change_requests_router
from app.api.schedule_change_requests import self_router as own_secondment_schedule_router
app.include_router(schedule_change_versions_router)
app.include_router(schedule_change_requests_router)
app.include_router(own_secondment_schedule_router)

from app.api.schedule_edit import router as schedule_edit_router
app.include_router(schedule_edit_router)

from app.api.schedule_week import router as schedule_week_router
app.include_router(schedule_week_router)

from app.api.schedule_period import router as schedule_period_router
app.include_router(schedule_period_router)

from app.api.schedule_calendar import router as schedule_calendar_router
app.include_router(schedule_calendar_router)

from app.api.overtime_cap_preview import router as overtime_cap_preview_router
app.include_router(overtime_cap_preview_router)

from app.api.overtime_cap import router as overtime_cap_router
app.include_router(overtime_cap_router)

from app.api.outing_execution import router as outing_execution_router
app.include_router(outing_execution_router)

from app.api.trip_execution import router as trip_execution_router
app.include_router(trip_execution_router)

from app.api.exempt_versions import router as exempt_versions_router
app.include_router(exempt_versions_router)

from app.api.exempt_execution import router as exempt_execution_router
app.include_router(exempt_execution_router)

from app.api.public_attendance import router as public_attendance_router
app.include_router(public_attendance_router)
app.include_router(piecework_router)
app.include_router(piecework_prices_router)

from app.api.annual_payments import router as annual_payments_router
app.include_router(annual_payments_router)
from app.api.annual_opening_sources import router as annual_opening_sources_router
app.include_router(annual_opening_sources_router)
from app.api.annual_opening_reviews import router as annual_opening_reviews_router
app.include_router(annual_opening_reviews_router)
from app.api.payroll_source_documents import router as payroll_source_documents_router
app.include_router(payroll_source_documents_router)
from app.api.legacy_payroll_document_links import router as legacy_payroll_document_links_router
app.include_router(legacy_payroll_document_links_router)
from app.api.annual_balances import router as annual_balances_router
app.include_router(annual_balances_router)

from app.api.annual_recoveries import router as annual_recoveries_router
app.include_router(annual_recoveries_router)

from app.api.salary_contract_basis import router as salary_contract_basis_router
app.include_router(salary_contract_basis_router)

from app.api.leave_proofs import router as leave_proofs_router
app.include_router(leave_proofs_router)

from app.api.payroll_attendance_periods import router as payroll_attendance_periods_router
app.include_router(payroll_attendance_periods_router)

from app.api.payroll_attendance_report import router as payroll_attendance_report_router
app.include_router(payroll_attendance_report_router)

from app.api.flow_inbox import router as flow_inbox_router
app.include_router(flow_inbox_router)
