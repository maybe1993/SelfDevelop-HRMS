"""CSRF Origin 校验回归测试。

服务器实测教训（2026-10-06）：.env 里 CORS_ORIGINS 只配了 localhost:8080，
用户通过 http://<IP>:8080 访问时，改密/登出等所有非 GET 请求的 Origin
不在白名单内，全部被 403（CSRF_FORBIDDEN）拦截——且中间件拒绝不产生日志。
只有 login 被豁免，于是"能登录、改不了密码"。

修复：同源请求（Origin 与 Host 头一致）天然放行，跨域仍以 CORS_ORIGINS
白名单为准。本文件锁定该行为，防止回归。
"""
import pytest
from fastapi.testclient import TestClient

from app.core.security import is_same_origin
from app.main import app

client = TestClient(app)


def _post_logout(origin=None, host="47.103.70.98:8080", headers=None):
    """对 logout 发起 POST：该端点在通过 Origin 关卡后、会话关卡前
    会因缺少 CSRF 头返回 CSRF_TOKEN_MISMATCH——恰好可用来区分
    "被 Origin 关卡拒绝"（CSRF_FORBIDDEN）与"通过 Origin 关卡"。"""
    h = dict(headers or {})
    if origin is not None:
        h["Origin"] = origin
    if host is not None:
        h["Host"] = host
    return client.post("/api/v1/auth/logout", headers=h)


class TestSameOriginAllowed:
    def test_ip_access_change_password_not_origin_blocked(self):
        """事故场景：IP 直接访问，同源 POST 必须通过 Origin 关卡。
        返回 CSRF_TOKEN_MISMATCH（缺 cookie）而非 CSRF_FORBIDDEN。"""
        r = client.post(
            "/api/v1/auth/change-password",
            headers={"Origin": "http://47.103.70.98:8080", "Host": "47.103.70.98:8080"},
        )
        assert r.status_code == 403
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"

    def test_same_origin_logout_passes_origin_gate(self):
        r = _post_logout(origin="http://47.103.70.98:8080")
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"

    def test_localhost_origin_with_localhost_host(self):
        r = _post_logout(origin="http://localhost:8080", host="localhost:8080")
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"

    def test_default_port_equivalence(self):
        """Origin http://x（默认 80）与 Host x:80 视为同源。"""
        r = _post_logout(origin="http://hrms.example.com", host="hrms.example.com:80")
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"

    def test_https_origin_scheme_ignored_behind_proxy(self):
        """TLS 在反代终结：Origin https / Host http 属同一站点。
        scheme 不参与同源判定（host:port 一致即可）。"""
        r = _post_logout(origin="https://hrms.example.com", host="hrms.example.com")
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"

    def test_no_origin_passes_gate(self):
        """服务端/脚本调用无 Origin：走双提交校验，不被 Origin 关卡拒绝。"""
        r = _post_logout(origin=None)
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"


class TestCrossOriginBlocked:
    def test_evil_origin_rejected(self):
        """跨域 Origin 即使 Host 是本站也必须拒绝（fail-closed）。"""
        r = _post_logout(origin="http://evil.example.com", host="47.103.70.98:8080")
        assert r.status_code == 403
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_prefix_similarity_not_same_origin(self):
        """禁止前缀匹配：evil.com 与 evil.com.attacker.com 必须区分。"""
        r = _post_logout(origin="http://evil.com.attacker.com", host="attacker.com")
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_port_mismatch_rejected(self):
        r = _post_logout(origin="http://47.103.70.98:9999", host="47.103.70.98:8080")
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_malformed_origin_rejected(self):
        r = _post_logout(origin="not-a-url", host="47.103.70.98:8080")
        assert r.status_code == 403
        assert r.json()["code"] in ("CSRF_INVALID", "CSRF_FORBIDDEN")


class TestLoginExempt:
    def test_login_exempt_from_origin_gate(self):
        """login 无会话可用，必须豁免（即使跨域 Origin 也不在关卡拒绝）。
        这里只验证不被 CSRF_FORBIDDEN 拦截（后续失败来自业务逻辑）。"""
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "x", "password": "y"},
            headers={"Origin": "http://evil.example.com", "Host": "47.103.70.98:8080"},
        )
        assert r.json().get("code") != "CSRF_FORBIDDEN"


class TestIsSameOriginUnit:
    @pytest.mark.parametrize(
        "origin,host,expected",
        [
            ("http://a.example.com:8080", "a.example.com:8080", True),
            ("https://a.example.com", "a.example.com", True),
            ("http://a.example.com", "a.example.com:80", True),
            ("https://a.example.com", "a.example.com:443", True),
            ("http://a.example.com:8080", "b.example.com:8080", False),
            ("http://a.example.com:8080", "a.example.com:8081", False),
            ("", "a.example.com", False),
            ("http://a.example.com", "", False),
            ("not-a-url", "a.example.com", False),
            ("http://a.example.com:abc", "a.example.com", False),
            ("http://a.example.com.", "a.example.com", False),
        ],
    )
    def test_matrix(self, origin, host, expected):
        assert is_same_origin(origin, host) is expected
