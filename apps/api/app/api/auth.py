"""认证 API：登录 / 登出 / 修改密码 / 当前用户。

安全要点（见 docs/design/rbac-and-security-design.md）：
- 登录失败统一提示，防用户名枚举
- 失败计数与锁定在服务端持久化
- 首次登录强制改密
- CSRF 双提交由 main.py 中间件统一校验
- 审计：登录成功/失败均记录（不含口令）
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.login_access import current_login, clean_user_sessions
from app.core.cache import get_redis
from app.core.config import get_settings
from app.core.db import get_session
from app.core.logging import get_logger
from app.core.security import (
    GENERIC_LOGIN_ERROR,
    LockoutState,
    hash_password,
    register_failure,
    register_success,
    remaining_lock_seconds,
    verify_password,
)
from app.core.session import (
    build_session_payload,
    invalidate_session,
    is_session_expired,
    load_session,
    new_csrf_token,
    new_session_id,
    session_cookie_kwargs,
    store_csrf,
    store_session,
)
from app.models.system import DataScopeRule, Role, RolePermission, User, UserRole
from app.services.password_policy import check_password, lock_policy, read_policy

logger = get_logger("hrms.auth")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=64)


class LoginResponse(BaseModel):
    message: str
    must_change_password: bool
    csrf_token: str
    user: dict


class ApiError(Exception):
    """带 HTTP 状态码的业务异常。

    注意：不能靠 `return {"code": ...}` 来表达错误——
    FastAPI 会把 dict 当作正常响应返回 HTTP 200，
    客户端与监控将无法区分成功与失败。必须显式抛异常或用 JSONResponse。
    """

    def __init__(self, code: str, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_session),
) -> dict:
    settings = get_settings()
    redis = get_redis()

    user = (
        await db.execute(select(User).where(User.username == payload.username).with_for_update().execution_options(populate_existing=True))
    ).scalar_one_or_none()

    # 统一提示：无论用户不存在还是密码错误，对外表现一致（防枚举）
    if user is None:
        logger.warning(
            "登录失败",
            extra={"username": payload.username, "reason": "user_not_found",
                   "ip": request.client.host if request.client else None},
        )
        raise ApiError("LOGIN_FAILED", GENERIC_LOGIN_ERROR)

    if user.status != "active":
        logger.warning("登录失败", extra={"username": payload.username, "reason": "inactive"})
        raise ApiError("LOGIN_FAILED", "账号已停用，请联系管理员")

    state = LockoutState(failed_attempts=user.failed_attempts, locked_until=user.locked_until)
    if state.is_locked:
        secs = remaining_lock_seconds(state)
        logger.warning("登录被锁定", extra={"username": payload.username, "remaining": secs})
        raise ApiError(
        "ACCOUNT_LOCKED", f"登录失败次数过多，账号已临时锁定，请 {secs // 60 + 1} 分钟后再试", status=423
    )

    if not verify_password(user.password_hash, payload.password):
        attempts, locked_until = register_failure(user.failed_attempts)
        user.failed_attempts = attempts
        user.locked_until = locked_until
        await db.commit()
        logger.warning(
            "登录失败",
            extra={"username": payload.username, "reason": "bad_password", "attempts": attempts},
        )
        # 安全：不得返回"还可尝试 N 次"。
        # 该提示只在用户存在时出现，攻击者可据此枚举账号（违反防枚举原则）。
        # 尝试次数改由账号锁定机制体现，不在错误信息中泄露。
        raise ApiError("LOGIN_FAILED", GENERIC_LOGIN_ERROR)

    from app.services.employment_cutoffs import login_account_expired
    if await login_account_expired(db, user):
        raise ApiError('LOGIN_FAILED', '原账号使用期已结束，请联系HR核对')

    # 登录成功：清零失败计数
    user.failed_attempts, user.locked_until = register_success()
    user.last_login_at = datetime.now(timezone.utc)

    # 装载权限
    role_rows = (
        await db.execute(
            select(Role).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id, Role.status == "active")
        )
    ).scalars().all()
    role_codes = [r.code for r in role_rows]
    role_ids = [r.id for r in role_rows]

    # 权限码用一条 JOIN 取回，避免逐角色 N+1 查询
    perms: list[str] = []
    if role_ids:
        perms = list(
            (
                await db.execute(
                    text(
                        "SELECT p.code FROM permission p "
                        "JOIN role_permission rp ON rp.permission_id = p.id "
                        "WHERE rp.role_id = ANY(:ids)"
                    ),
                    {"ids": role_ids},
                )
            ).scalars()
        )

    from app.services.permissions import scopes_for_roles

    scope_rows = (await db.execute(select(DataScopeRule).where(DataScopeRule.role_id.in_(role_ids)))).scalars().all() if role_ids else []
    scopes = scopes_for_roles(role_rows, scope_rows)
    from app.services.field_visibility import policies_for_roles, FieldVisibilityError
    try:
        field_visibility = policies_for_roles(role_rows)
    except FieldVisibilityError:
        raise ApiError('FIELD_VISIBILITY_INVALID', '角色的内容显示设置需要核对，请联系系统管理员', status=403) from None

    session_id = new_session_id()
    csrf = new_csrf_token()
    payload_data = build_session_payload(
        user_id=user.id,
        username=user.username,
        employee_id=user.employee_id,
        permission_codes=sorted(set(perms)),
        role_codes=sorted(set(role_codes)),
        is_super=any(r.is_super for r in role_rows),
        scopes=scopes,
        field_visibility=field_visibility,
    )
    payload_data["session_version"] = user.session_version
    await store_session(redis, session_id, payload_data, settings.SESSION_TTL_SECONDS)
    await store_csrf(redis, session_id, csrf, settings.SESSION_TTL_SECONDS)

    await db.commit()
    response.set_cookie(
        **session_cookie_kwargs(
            session_id,
            secure=settings.COOKIE_SECURE,
            samesite=settings.COOKIE_SAMESITE,
            max_age_seconds=settings.SESSION_TTL_SECONDS,
        )
    )
    # CSRF token 以非 HttpOnly cookie 下发，供前端读取并放入请求头（双提交）
    # starlette 要求 samesite 为小写字面量；配置里存首字母大写，此处转换
    samesite_literal = settings.COOKIE_SAMESITE.lower()  # type: ignore[assignment]
    response.set_cookie(
        "csrf_token", csrf, httponly=False, secure=settings.COOKIE_SECURE,
        samesite=samesite_literal, max_age=settings.SESSION_TTL_SECONDS, path="/",
    )

    logger.info("登录成功", extra={"user_id": user.id, "username": user.username})

    return {
        "message": "登录成功",
        "must_change_password": user.must_change_password,
        "csrf_token": csrf,
        "user": {"id": user.id, "username": user.username, "employee_id": user.employee_id},
    }


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict:
    session_id = request.cookies.get("session_id")
    if session_id:
        await invalidate_session(get_redis(), session_id)
    response.delete_cookie("session_id", path="/")
    response.delete_cookie("csrf_token", path="/")
    logger.info("登出成功")
    return {"message": "已退出登录"}


@router.get("/password-policy")
async def password_requirements(request: Request, db: AsyncSession = Depends(get_session)):
    await current_login(request, db, allow_password_change=True)
    return await read_policy(db)


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_session),
) -> dict:
    await lock_policy(db)
    _, user = await current_login(request, db, allow_password_change=True, lock=True)
    redis = get_redis()

    if not verify_password(user.password_hash, payload.old_password):
        logger.warning("修改密码失败", extra={"user_id": user.id, "reason": "wrong_old_password"})
        raise ApiError("OLD_PASSWORD_WRONG", "原密码不正确，请重新输入", status=400)

    if payload.old_password == payload.new_password:
        raise ApiError("PASSWORD_UNCHANGED", "新密码不能与原密码相同", status=400)

    await check_password(db, payload.new_password)
    try:
        user.password_hash = hash_password(payload.new_password)
    except ValueError as exc:
        raise ApiError("PASSWORD_TOO_LONG", str(exc), status=422)

    user.must_change_password = False
    user.session_version += 1
    await db.commit()

    # 改密后强制所有会话失效（含当前会话），要求重新登录
    await clean_user_sessions(redis, [user.id])
    response.delete_cookie("session_id", path="/")
    response.delete_cookie("csrf_token", path="/")
    logger.info("密码修改成功", extra={"user_id": user.id})
    return {"message": "密码修改成功，请重新登录"}


@router.get("/me")
async def me(request: Request, db: AsyncSession = Depends(get_session)) -> dict:
    sess, user = await current_login(request, db, allow_password_change=True)
    return {
        "user_id": sess["user_id"], "username": sess["username"],
        "employee_id": sess.get("employee_id"),
        "permissions": [] if user.must_change_password else sess.get("permission_codes", []),
        "field_visibility": {} if user.must_change_password else sess.get("field_visibility", {}),
        "roles": sess.get("role_codes", []),
        "is_super": bool(sess.get("is_super", False)) and not user.must_change_password,
        "data_scope_unrestricted": not user.must_change_password and (
            bool(sess.get("is_super", False)) or "company" in (sess.get("scopes") or {})),
        "must_change_password": user.must_change_password,
    }
