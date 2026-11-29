"""会话管理（Redis 存储，服务端权威）。

会话而非 JWT：可即时撤销、可强制下线，符合"管理员可撤销会话"要求。
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone

SESSION_PREFIX = "session:"
CSRF_PREFIX = "csrf:"


def new_session_id() -> str:
    """生成不可猜测的会话 id（256 位熵）。"""
    return secrets.token_urlsafe(32)


def new_csrf_token() -> str:
    """生成 CSRF 双提交 token。"""
    return secrets.token_urlsafe(32)


def session_key(session_id: str) -> str:
    return f"{SESSION_PREFIX}{session_id}"


def csrf_key(session_id: str) -> str:
    return f"{CSRF_PREFIX}{session_id}"


def build_session_payload(
    *,
    user_id: int,
    username: str,
    employee_id: int | None,
    permission_codes: list[str],
    role_codes: list[str],
    is_super: bool,
    scopes: dict[str, list[int]],
    field_visibility: dict | None = None,
) -> dict:
    """构造会话载荷。会话内缓存权限，避免每请求查库。

    注意：权限变更后需**主动失效会话**（见 invalidate_session），
    否则旧权限会残留到会话过期。
    """
    from app.services.field_visibility import checked_policy
    return {
        "user_id": user_id,
        "username": username,
        "employee_id": employee_id,
        "permission_codes": permission_codes,
        "role_codes": role_codes,
        "is_super": is_super,
        "scopes": scopes,
        "field_visibility": checked_policy(field_visibility),
        "issued_at": datetime.now(timezone.utc).isoformat(),
    }


async def store_session(redis, session_id: str, payload: dict, ttl_seconds: int) -> None:
    await redis.set(session_key(session_id), json.dumps(payload), ex=ttl_seconds)


async def load_session(redis, session_id: str) -> dict | None:
    raw = await redis.get(session_key(session_id))
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # 会话数据损坏：清理并视为未登录，不抛 500
        await redis.delete(session_key(session_id))
        return None


async def invalidate_session(redis, *session_ids: str) -> None:
    """注销/撤销会话（登出、管理员强制下线、权限变更后失效）。

    支持批量：一次往返删除多个会话键及其 CSRF 键。
    """
    if not session_ids:
        return
    keys: list[str] = []
    for sid in session_ids:
        keys.append(session_key(sid))
        keys.append(csrf_key(sid))
    await redis.delete(*keys)


async def invalidate_sessions_for_users(
    redis, user_ids, batch_size: int = 500
) -> int:
    """使指定用户的所有会话立即失效（权限变更后调用）。

    会话载荷里缓存了 permission_codes（避免每请求查库），角色授权变更后
    旧会话会带着旧权限直到过期——服务端权威原则要求变更即时生效，
    这里扫描并删除目标用户的全部会话（CSRF 键随会话一并清理）。
    返回失效的会话数量。
    """
    ids = {int(u) for u in user_ids if u is not None}
    if not ids:
        return 0
    invalidated = 0
    batch: list[str] = []
    async for key in redis.scan_iter(match=f"{SESSION_PREFIX}*", count=200):
        try:
            raw = await redis.get(key)
            payload = json.loads(raw) if raw else None
        except (json.JSONDecodeError, TypeError):
            payload = None
        if payload and payload.get("user_id") in ids:
            batch.append(key[len(SESSION_PREFIX):])
            if len(batch) >= batch_size:
                await invalidate_session(redis, *batch)
                invalidated += len(batch)
                batch = []
    if batch:
        await invalidate_session(redis, *batch)
        invalidated += len(batch)
    return invalidated


async def touch_session(redis, session_id: str, ttl_seconds: int) -> None:
    """滑动续期：活跃用户不被强制登出。"""
    await redis.expire(session_key(session_id), ttl_seconds)


async def store_csrf(redis, session_id: str, token: str, ttl_seconds: int) -> None:
    await redis.set(csrf_key(session_id), token, ex=ttl_seconds)


async def verify_csrf(redis, session_id: str, provided_token: str | None) -> bool:
    """校验双提交 token。

    要求服务端存储值与请求头/表单值一致。
    使用常量时间比较，避免时序侧信道。
    """
    if not provided_token:
        return False
    stored = await redis.get(csrf_key(session_id))
    if not stored:
        return False
    return secrets.compare_digest(stored, provided_token)


def is_session_expired(issued_at: str, absolute_ttl_seconds: int, now: datetime | None = None) -> bool:
    """绝对超时判断（滑动续期不能突破绝对上限）。"""
    now = now or datetime.now(timezone.utc)
    try:
        issued = datetime.fromisoformat(issued_at)
    except (TypeError, ValueError):
        return True  # 解析失败视为过期，fail-safe
    if issued.tzinfo is None:
        issued = issued.replace(tzinfo=timezone.utc)
    return now - issued > timedelta(seconds=absolute_ttl_seconds)


def session_cookie_kwargs(
    value: str,
    *,
    secure: bool,
    samesite: str,
    max_age_seconds: int,
    domain: str | None = None,
) -> dict:
    """统一 Cookie 参数，避免各处写法不一致导致安全遗漏。

    注意：必须传入真实的 **value**。
    服务器实测踩坑：此前此函数只返回 key 等属性、不含 value，
    登录后 Set-Cookie 变成 session_id=""，会话形同虚设，
    而所有静态检查与语法检查都发现不了。

    Raises:
        ValueError: value 为空 —— 宁可报错也不下发空 Cookie。
    """
    if not value:
        raise ValueError("会话 Cookie 的 value 不能为空")
    if samesite not in ("Lax", "Strict", "None"):
        raise ValueError(f"非法 SameSite：{samesite}")
    return {
        "key": "session_id",
        "value": value,
        "httponly": True,
        "secure": secure,
        "samesite": samesite,
        "max_age": max_age_seconds,
        "path": "/",
        "domain": domain,
    }
