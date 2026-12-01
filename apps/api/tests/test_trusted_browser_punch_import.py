"""旧范围矩阵只桥接浏览器精确POST；Portal和HMAC不接入模拟登录。"""
import pytest
from httpx import URL

from app.api import attendance, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


TARGET = ('POST', '/api/v1/attendance/import/punches')
OLD_TARGET = ('POST', '/api/v1/attendance/calculate')
EXTERNAL = '/api/v1/external/v1/attendance/import/punches'
PORTAL = '/api/v1/my/requests'


class Client:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        module = scheduling if path == OLD_TARGET[1] else attendance
        token = request.headers.get(adapter.HEADER)
        if token is None:
            return await module.current_login(request, None, lock=True)
        assert await module.current_login(request, None, lock=True) is None
        active = {adapter.HEADER: token}
        wrong = [scope_request(verb, path, active) for verb in ('GET', 'PUT', 'PATCH', 'DELETE', 'OPTIONS')]
        wrong += [scope_request(method, path + suffix, active) for suffix in ('/', '/17', '/extra')]
        wrong += [scope_request('POST', other, active) for other in (EXTERNAL, PORTAL, '/api/v1/attendance/import/precheck')]
        wrong += [scope_request(method, path), scope_request(method, path, {adapter.HEADER: 'unknown'})]
        cross = OLD_TARGET if (method, path) == TARGET else TARGET
        wrong.append(scope_request(*cross, active))
        for candidate in wrong:
            with pytest.raises(LoginAccessError):
                await attendance.current_login(candidate, None, lock=True)
        # 已登记身份和活跃标记也不能跳过真正Cookie认证。
        for cookie in ('session_id=', 'session_id=synthetic'):
            calls = []

            async def genuine(candidate, db, **kwargs):
                calls.append((candidate, db, kwargs))
                raise LoginAccessError()

            candidate = scope_request(method, path, dict(active, Cookie=cookie))
            with self.monkeypatch.context() as check:
                check.setattr(adapter, 'real_current_login', genuine)
                with pytest.raises(LoginAccessError):
                    await module.current_login(candidate, None, lock=True)
            assert calls == [(candidate, None, {'lock': True})]
        for change in ('replaced', 'removed'):
            with self.monkeypatch.context() as check:
                if change == 'replaced':
                    check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
                else:
                    check.delitem(app.dependency_overrides, get_current_principal)
                with pytest.raises(LoginAccessError):
                    await module.current_login(request, None, lock=True)
        return await module.current_login(request, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_browser_import_legacy_bridge_is_exact_and_never_authenticates_portal_or_hmac(monkeypatch):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch)
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert await client.request(*TARGET) is None
        with pytest.raises(LoginAccessError):
            await attendance.current_login(client.captured, None, lock=True)
        invalid = [(verb, TARGET[1]) for verb in ('GET', 'PUT', 'PATCH', 'DELETE')]
        invalid += [('POST', path) for path in (TARGET[1] + '/', TARGET[1] + '/extra',
            TARGET[1] + '/17', EXTERNAL, PORTAL, '/api/v1/attendance/import/precheck')]
        for method, path in invalid:
            with pytest.raises(LoginAccessError):
                await client.request(method, path)
            assert client.captured.headers.get(adapter.HEADER) is None
        assert await client.request(*OLD_TARGET) is None
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured, None, lock=True)
        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request(*TARGET)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()
