"""CSRF Origin 校验回归测试。

服务器实测教训（2026-10-06）：.env 里 CORS_ORIGINS 只配了 localhost:8080，
用户通过 http://<IP>:8080 访问时，改密/登出等所有非 GET 请求的 Origin
不在白名单内，全部被 403（CSRF_FORBIDDEN）拦截——且中间件拒绝不产生日志。
只有 login 被豁免，于是"能登录、改不了密码"。

修复：同源请求（Origin 与 Host 头一致）在 Origin 关卡放行（跨域仍以
CORS_ORIGINS 白名单严格判定，fail-closed）。放行后直接进入端点处理，
不再走双提交校验（本站前端总是能带上正确的 token；双提交防的是
跨域伪造，与 Origin 关卡是同一威胁模型的重复防线）。

断言语义（容器内实测确认）：
- 同源 + 无会话 cookie 的 logout → 200（无会话可清理，幂等成功）
- 同源 + 无会话 cookie 的 change-password → 401 UNAUTHENTICATED（端点会话检查）
- 跨域 Origin → 403 CSRF_FORBIDDEN（Origin 关卡拒绝）
- 无 Origin（服务端/脚本）→ 403 CSRF_TOKEN_MISMATCH（双提交关卡）
"""
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from app.core.db import service_database_pool
from app.core.security import is_same_origin
from app.main import app


@pytest.fixture
def client(monkeypatch):
    @asynccontextmanager
    async def database_lifespan(_app):
        # HTTP 检查的数据库池随测试客户端一起启动，在同一个事件循环中释放。
        async with service_database_pool():
            yield

    monkeypatch.setattr(app.router, "lifespan_context", database_lifespan)
    with TestClient(app) as scoped_client:
        yield scoped_client


def _post_logout(client, origin=None, host="47.103.70.98:8080"):
    h = {}
    if origin is not None:
        h["Origin"] = origin
    if host is not None:
        h["Host"] = host
    return client.post("/api/v1/auth/logout", headers=h)


class TestSameOriginAllowed:
    def test_ip_access_change_password_passes_origin_gate(self, client):
        """事故场景：IP 直接访问，同源 POST 必须通过 Origin 关卡。
        放行后到达端点，因无会话返回 401 UNAUTHENTICATED
        （而非 Origin 关卡的 CSRF_FORBIDDEN）。"""
        r = client.post(
            "/api/v1/auth/change-password",
            json={"old_password": "x-too-short", "new_password": "y-not-used-1"},
            headers={"Origin": "http://47.103.70.98:8080", "Host": "47.103.70.98:8080"},
        )
        # 密码字段须通过 pydantic 长度校验，才会走到端点内的会话检查
        assert r.status_code == 401
        assert r.json()["code"] == "UNAUTHENTICATED"

    def test_same_origin_logout_succeeds(self, client):
        """同源 logout 无会话时幂等成功（容器内实测 200）。"""
        r = _post_logout(client, origin="http://47.103.70.98:8080")
        assert r.status_code == 200
        assert r.json()["message"] == "已退出登录"

    def test_localhost_origin_with_localhost_host(self, client):
        r = _post_logout(client, origin="http://localhost:8080", host="localhost:8080")
        assert r.status_code == 200

    def test_default_port_equivalence(self, client):
        """Origin http://x（默认 80）与 Host x:80 视为同源。"""
        r = _post_logout(client, origin="http://hrms.example.com", host="hrms.example.com:80")
        assert r.status_code == 200

    def test_https_origin_scheme_ignored_behind_proxy(self, client):
        """TLS 在反代终结：Origin https://x 与 Host x 同一站点（端口语义：
        Host 无显式端口时取 Origin 的端口）。"""
        r = _post_logout(client, origin="https://hrms.example.com", host="hrms.example.com")
        assert r.status_code == 200

    def test_origin_explicit_port_host_plain(self, client):
        """Origin 带 8080、Host 无端口 → Host 取 Origin 端口，同源。"""
        r = _post_logout(client, origin="http://hrms.example.com:8080", host="hrms.example.com")
        assert r.status_code == 200


class TestCrossOriginBlocked:
    def test_evil_origin_rejected(self, client):
        """跨域 Origin 即使 Host 是本站也必须拒绝（fail-closed）。"""
        r = _post_logout(client, origin="http://evil.example.com", host="47.103.70.98:8080")
        assert r.status_code == 403
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_testserver_default_host_foreign_origin_rejected(self, client):
        """TestClient 默认 Host（testserver）与外来 Origin 不同源。"""
        r = client.post("/api/v1/auth/logout", headers={"Origin": "http://47.103.70.98:8080"})
        assert r.status_code == 403
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_prefix_similarity_not_same_origin(self, client):
        """禁止前缀匹配：evil.com 与 evil.com.attacker.com 必须区分。"""
        r = _post_logout(client, origin="http://evil.com.attacker.com", host="attacker.com")
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_port_mismatch_rejected(self, client):
        r = _post_logout(client, origin="http://47.103.70.98:9999", host="47.103.70.98:8080")
        assert r.json()["code"] == "CSRF_FORBIDDEN"

    def test_malformed_origin_rejected(self, client):
        r = _post_logout(client, origin="not-a-url", host="47.103.70.98:8080")
        assert r.status_code == 403
        assert r.json()["code"] in ("CSRF_INVALID", "CSRF_FORBIDDEN")


class TestNoOriginFallsToDoubleSubmit:
    def test_no_origin_goes_to_csrf_token_check(self, client):
        """服务端/脚本调用无 Origin：不做 Origin 判定，走双提交校验。
        无 cookie → CSRF_TOKEN_MISMATCH（而非 CSRF_FORBIDDEN）。"""
        r = _post_logout(client, origin=None)
        assert r.status_code == 403
        assert r.json()["code"] == "CSRF_TOKEN_MISMATCH"


class TestLoginExempt:
    def test_login_exempt_from_origin_gate(self, client):
        """login 无会话可用，必须豁免（即使跨域 Origin 也不在关卡拒绝）。
        login 会查询用户，须连接独立测试数据库。
        断言：响应不是 Origin 关卡的 CSRF_FORBIDDEN（失败来自业务逻辑）。"""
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
            # Host 无显式端口 → 取 Origin 的端口
            ("https://a.example.com:8443", "a.example.com", True),
            ("http://a.example.com:8080", "a.example.com", True),
            ("http://a.example.com:8080", "b.example.com:8080", False),
            ("http://a.example.com:8080", "a.example.com:8081", False),
            ("http://a.example.com", "a.example.com:443", False),
            ("", "a.example.com", False),
            ("http://a.example.com", "", False),
            ("not-a-url", "a.example.com", False),
            ("http://a.example.com:abc", "a.example.com", False),
            ("http://a.example.com.", "a.example.com", False),
        ],
    )
    def test_matrix(self, origin, host, expected):
        assert is_same_origin(origin, host) is expected
