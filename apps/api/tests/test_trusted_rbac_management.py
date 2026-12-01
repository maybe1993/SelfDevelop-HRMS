"""只衔接六个旧RBAC管理样本；Cookie、Portal及跨模块标记始终交给核心认证。"""
import pytest
from httpx import URL

from app.api import payroll, rbac, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


TARGETS = (
    ('POST', '/api/v1/rbac/roles'), ('PATCH', '/api/v1/rbac/roles/17'),
    ('POST', '/api/v1/rbac/roles/17/permissions'), ('POST', '/api/v1/rbac/users'),
    ('PATCH', '/api/v1/rbac/users/23'), ('POST', '/api/v1/rbac/users/match-employees'),
)
PORTAL = ('POST', '/api/v1/payroll/my/payslips/17/acknowledge')
ATTENDANCE = ('POST', '/api/v1/attendance/calculate')


class Client:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        token = request.headers.get(adapter.HEADER)
        if token is None or not adapter._rbac_management_target((method, path)):
            return await rbac.current_login(request, None, lock=True)
        assert await rbac.current_login(request, None, lock=True) is None
        active = {adapter.HEADER: token}
        invalid = [scope_request(verb, path, active) for verb in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
                   if verb != method]
        invalid += [scope_request(method, path + suffix, active) for suffix in ('/', '/extra')]
        invalid += [scope_request(*ATTENDANCE, active), scope_request(*PORTAL, active),
                    scope_request(method, path), scope_request(method, path, {adapter.HEADER: 'unknown-marker'})]
        invalid += [scope_request(*target, active) for target in TARGETS if target != (method, path)]
        for number in ('17', '23'):
            if '/' + number in path:
                invalid += [scope_request(method, path.replace('/' + number, '/' + bad), active)
                            for bad in ('0', '-1', '01', '1.0')]
        for candidate in invalid:
            with pytest.raises(LoginAccessError):
                await rbac.current_login(candidate, None, lock=True)
        # 同一有效RBAC标记也不能在另一个模块直接得到私有支持。
        for module in (scheduling, payroll):
            with pytest.raises(LoginAccessError):
                await module.current_login(request, None, lock=True)
        for cookie in ('session_id=', 'session_id=synthetic'):
            calls = []

            async def core_auth(candidate, db, **kwargs):
                calls.append((candidate, db, kwargs))
                raise LoginAccessError()

            candidate = scope_request(method, path, dict(active, Cookie=cookie))
            with self.monkeypatch.context() as check:
                check.setattr(adapter, 'real_current_login', core_auth)
                with pytest.raises(LoginAccessError):
                    await rbac.current_login(candidate, None, lock=True)
            assert calls == [(candidate, None, {'lock': True})]
        for change in ('removed', 'replaced'):
            with self.monkeypatch.context() as check:
                if change == 'removed':
                    check.delitem(app.dependency_overrides, get_current_principal)
                else:
                    check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
                with pytest.raises(LoginAccessError):
                    await rbac.current_login(request, None, lock=True)
        return await rbac.current_login(request, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('method,path', TARGETS)
async def test_rbac_exact_paths_require_own_live_marker_registered_identity_and_no_cookie(monkeypatch, method, path):
    def expected():
        return None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch)
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert await client.request(method, path) is None
        with pytest.raises(LoginAccessError):
            await rbac.current_login(client.captured, None, lock=True)
        for verb, bad_path in [('GET', path), (method, path + '/'), (method, path + '/extra')]:
            with pytest.raises(LoginAccessError):
                await client.request(verb, bad_path)
            assert client.captured.headers.get(adapter.HEADER) is None
        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request(method, path)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_portal_and_cross_module_requests_never_receive_rbac_private_support(monkeypatch):
    def expected():
        return None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch)
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert await client.request(*TARGETS[0]) is None
        expired = client.captured.headers[adapter.HEADER]
        for marker in (None, 'unknown-marker', expired):
            headers = {} if marker is None else {adapter.HEADER: marker}
            with pytest.raises(LoginAccessError):
                await client.request(*PORTAL, headers=headers)
            assert client.captured.headers.get(adapter.HEADER) == marker
            with pytest.raises(LoginAccessError):
                await payroll.current_login(client.captured, None, lock=True)
        # 考勤旧矩阵仍有自己的有效支持，但RBAC不接受它。
        class AttendanceClient:
            async def request(self, method, url, headers=None):
                request = scope_request(method, url, dict(headers or {}))
                assert await scheduling.current_login(request, None, lock=True) is None
                with pytest.raises(LoginAccessError):
                    await rbac.current_login(request, None, lock=True)
            async def aclose(self):
                return None
        attendance_client = AttendanceClient()
        adapter.install_trusted_attendance_requests(attendance_client, monkeypatch)
        adapter.register_trusted_override(attendance_client, expected)
        try:
            await attendance_client.request(*ATTENDANCE)
        finally:
            await attendance_client.aclose()
    finally:
        await client.aclose()
