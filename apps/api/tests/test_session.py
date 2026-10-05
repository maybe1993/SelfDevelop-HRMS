"""会话管理测试。

覆盖：token 强度、载荷完整性、绝对超时、Cookie 安全属性、CSRF 校验。
"""
from typing import TypedDict

import pytest

from app.core.session import (
    build_session_payload,
    csrf_key,
    is_session_expired,
    new_csrf_token,
    new_session_id,
    session_cookie_kwargs,
    session_key,
)


class TestTokenGeneration:
    def test_session_id_is_long_and_random(self):
        sid = new_session_id()
        # 256 位熵 → token_urlsafe(32) 约 43 字符
        assert len(sid) >= 32

    def test_session_ids_unique(self):
        assert len({new_session_id() for _ in range(100)}) == 100

    def test_csrf_token_unique(self):
        assert len({new_csrf_token() for _ in range(100)}) == 100

    def test_keys_are_namespaced(self):
        sid = "abc"
        assert session_key(sid) == "session:abc"
        assert csrf_key(sid) == "csrf:abc"

    def test_session_and_csrf_keys_differ(self):
        assert session_key("x") != csrf_key("x")


class _PayloadArgs(TypedDict):
    user_id: int
    username: str
    employee_id: int | None
    permission_codes: list[str]
    role_codes: list[str]
    is_super: bool
    scopes: dict[str, list[int]]


class TestSessionPayload:
    PAYLOAD_ARGS: _PayloadArgs = {
        "user_id": 1,
        "username": "hr01",
        "employee_id": 10,
        "permission_codes": ["employee:read"],
        "role_codes": ["hr"],
        "is_super": False,
        "scopes": {"dept": [5]},
    }

    def test_payload_contains_all_fields(self):
        p = build_session_payload(**self.PAYLOAD_ARGS)
        for key in ("user_id", "username", "employee_id", "permission_codes",
                    "role_codes", "is_super", "scopes", "issued_at"):
            assert key in p

    def test_payload_has_issued_at(self):
        assert build_session_payload(**self.PAYLOAD_ARGS)["issued_at"]

    def test_never_contains_password(self):
        """会话载荷绝不能包含口令或哈希。"""
        p = build_session_payload(**self.PAYLOAD_ARGS)
        assert "password" not in p
        assert "password_hash" not in p


class TestAbsoluteExpiry:
    def test_not_expired_when_fresh(self):
        import datetime as dt
        issued = dt.datetime.now(dt.timezone.utc).isoformat()
        assert is_session_expired(issued, absolute_ttl_seconds=43200) is False

    def test_expired_after_absolute_ttl(self):
        import datetime as dt
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=13)).isoformat()
        assert is_session_expired(old, absolute_ttl_seconds=43200) is True

    def test_malformed_timestamp_is_treated_expired(self):
        """解析失败必须 fail-safe 视为过期，不能放行。"""
        assert is_session_expired("not-a-timestamp", 43200) is True

    def test_none_timestamp_treated_expired(self):
        assert is_session_expired(None, 43200) is True


class TestCookieSecurity:
    def test_httponly_always_true(self):
        for samesite in ("Lax", "Strict", "None"):
            kw = session_cookie_kwargs("sid", secure=True, samesite=samesite, max_age_seconds=60)
            assert kw["httponly"] is True

    def test_secure_flag_honored(self):
        assert session_cookie_kwargs("sid", secure=True, samesite="Lax", max_age_seconds=60)["secure"] is True
        assert session_cookie_kwargs("sid", secure=False, samesite="Lax", max_age_seconds=60)["secure"] is False

    def test_path_is_root(self):
        assert session_cookie_kwargs("sid", secure=True, samesite="Lax", max_age_seconds=60)["path"] == "/"

    def test_invalid_samesite_rejected(self):
        with pytest.raises(ValueError):
            session_cookie_kwargs("sid", secure=True, samesite="Whatever", max_age_seconds=60)

    def test_empty_value_rejected(self):
        """空 value 必须报错——否则会下发 session_id="" 的无效 Cookie。

        服务器实测踩过这个坑：语法与静态检查都通过，登录却等于无效。
        """
        with pytest.raises(ValueError):
            session_cookie_kwargs("", secure=True, samesite="Lax", max_age_seconds=60)

    def test_value_is_included(self):
        """必须把真实会话 id 放进 value，否则 Cookie 为空。"""
        kw = session_cookie_kwargs("abc123", secure=True, samesite="Lax", max_age_seconds=60)
        assert kw["value"] == "abc123"
        assert kw["key"] == "session_id"

    def test_max_age_set(self):
        assert session_cookie_kwargs("sid", secure=True, samesite="Lax", max_age_seconds=900)["max_age"] == 900