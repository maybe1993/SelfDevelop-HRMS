"""密码哈希与登录失败锁定策略。

与数据库解耦的纯逻辑，便于在不启服务的情况下单元测试。
策略参数为**建议值**，可在配置中调整（见 docs/design/rbac-and-security-design.md §13）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# 建议值（待确认）：5 次失败锁定 15 分钟
MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(minutes=15)

# 通用登录失败提示：防用户名枚举（不可区分"用户不存在"与"密码错误"）
GENERIC_LOGIN_ERROR = "用户名或密码错误"


def hash_password(password: str) -> str:
    """Argon2id 哈希。

    注意：不能对超过 72 字节的密码做哈希（Argon2 原生截断），
    这里做前置校验，避免"两个不同密码因截断而等价"的安全隐患。
    """
    if len(password.encode("utf-8")) > 72:
        raise ValueError("密码过长（超过 72 字节），请缩短后重试")
    from argon2 import PasswordHasher

    return PasswordHasher().hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """校验密码。哈希损坏或校验异常一律返回 False，不抛给调用方。"""
    from argon2 import PasswordHasher
    from argon2.exceptions import (
        Argon2Error,
        InvalidHashError,
        VerificationError,
        VerifyMismatchError,
    )

    try:
        PasswordHasher().verify(password_hash, password)
        return True
    except (
        VerifyMismatchError,   # 密码不匹配（正常情况）
        VerificationError,     # 其他校验失败
        InvalidHashError,      # 哈希本身非法/损坏（服务器实测发现遗漏此项）
        Argon2Error,           # 兜底
    ):
        return False


def needs_rehash(password_hash: str) -> bool:
    """参数变更后需要重新哈希（登录时顺带升级，无需用户改密）。"""
    from argon2 import PasswordHasher

    try:
        return PasswordHasher().check_needs_rehash(password_hash)
    except Exception:  # noqa: BLE001 — 哈希损坏时保守处理
        return True


@dataclass(frozen=True)
class LockoutState:
    """登录失败锁定状态。"""

    failed_attempts: int
    locked_until: datetime | None

    @property
    def is_locked(self) -> bool:
        if self.locked_until is None:
            return False
        now = datetime.now(timezone.utc)
        # 统一为 UTC 比较，避免服务器本地时区差异导致判断错误
        lock_until = self.locked_until
        if lock_until.tzinfo is None:
            lock_until = lock_until.replace(tzinfo=timezone.utc)
        return now < lock_until


def is_locked(state: LockoutState) -> bool:
    return state.is_locked


def remaining_lock_seconds(state: LockoutState, now: datetime | None = None) -> int:
    """剩余锁定秒数（用于给用户明确提示还剩多久）。"""
    if state.locked_until is None:
        return 0
    now = now or datetime.now(timezone.utc)
    lock_until = state.locked_until
    if lock_until.tzinfo is None:
        lock_until = lock_until.replace(tzinfo=timezone.utc)
    return max(0, int((lock_until - now).total_seconds()))


def register_failure(
    attempts: int, now: datetime | None = None
) -> tuple[int, datetime | None]:
    """记录一次失败，返回 (累计失败次数, 锁定截止时间)。

    达到阈值即锁定；未达阈值不设锁定时间。
    """
    new_attempts = attempts + 1
    if new_attempts >= MAX_FAILED_ATTEMPTS:
        now = now or datetime.now(timezone.utc)
        return new_attempts, now + LOCK_DURATION
    return new_attempts, None


def register_success() -> tuple[int, datetime | None]:
    """登录成功：清零失败计数与锁定。"""
    return 0, None


# Origin/Host 端口比较用：显式端口号缺省时按 scheme 的默认端口处理
DEFAULT_PORTS = {"http": 80, "https": 443}


def is_same_origin(origin: str, host_header: str | None) -> bool:
    """判断 Origin 是否与请求的 Host 头同源（host[:port] 一致）。

    CSRF 防御的同源放行规则：浏览器发出的同源请求会携带本站 Origin，
    天然可信；跨域伪造请求的 Origin 是攻击者站点，与 Host 必然不同。
    scheme 不参与比较——反向代理终止 TLS 时 Origin 是 https 而
    Host/上游是 http，属同一站点。

    端口语义：
    - 任一侧显式带端口：直接比较端口；
    - Host 无显式端口：客户端是按其自身 scheme 的默认端口连接的，
      即 Origin 的端口（显式端口或 scheme 默认端口）。

    任一侧畸形（无法解析、缺 host、端口非法）一律返回 False（fail-closed）。
    """
    from urllib.parse import urlsplit

    if not origin or not host_header:
        return False
    try:
        o = urlsplit(origin)
        h = urlsplit(f"//{host_header}", scheme="http")
        if not (o.scheme and o.netloc and h.hostname and o.hostname is not None):
            return False
        origin_port = o.port if o.port is not None else DEFAULT_PORTS.get(o.scheme)
        host_port = h.port if h.port is not None else origin_port
    except ValueError:
        return False
    return o.hostname == h.hostname and origin_port == host_port