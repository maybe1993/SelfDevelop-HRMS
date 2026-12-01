"""工资管理旧模拟样本边界；本人确认始终委托真实登录，不代替真实账号检查。"""
import pytest
from httpx import URL

from app.api import payroll, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


TARGETS = (
    ('POST', '/api/v1/payroll/schemes'),
    ('POST', '/api/v1/payroll/schemes/17/publish'),
    ('POST', '/api/v1/payroll/schemes/17/unpublish'),
    ('POST', '/api/v1/payroll/schemes/17/items'),
    ('PUT', '/api/v1/payroll/schemes/17/items/23'),
    ('DELETE', '/api/v1/payroll/schemes/17/items/23'),
    ('POST', '/api/v1/payroll/details/17/payslip'),
    ('POST', '/api/v1/payroll/tasks/17/issue-payslips'),
)
OLD_TARGET = ('POST', '/api/v1/attendance/calculate')
PORTAL_TARGET = ('POST', '/api/v1/payroll/my/payslips/17/acknowledge')


def module_for(path):
    return scheduling if path == OLD_TARGET[1] else payroll


class Client:
    def __init__(self, monkeypatch, probe):
        self.monkeypatch, self.probe = monkeypatch, probe
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        module = module_for(path)
        token = request.headers.get(adapter.HEADER)
        if token is None or not adapter._supported_target((method, path)):
            return await module.current_login(request, None, lock=True)
        active = {adapter.HEADER: token}
        assert await module.current_login(request, None, lock=True) is None

        wrong = [scope_request(verb, path, active)
                 for verb in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE') if verb != method]
        wrong += [scope_request(method, path + suffix, active) for suffix in ('/', '/extra')]
        cross = OLD_TARGET if (method, path) != OLD_TARGET else self.probe
        wrong += [scope_request(*cross, active), scope_request(method, path),
                  scope_request(method, path, {adapter.HEADER: 'wrong-token'}),
                  scope_request(*PORTAL_TARGET, active)]
        for number in ('17', '23'):
            if '/' + number in path:
                wrong += [scope_request(method, path.replace('/' + number, '/' + bad), active)
                          for bad in ('0', '-1', '01', '1.0')]
        for candidate in wrong:
            with pytest.raises(LoginAccessError):
                await module_for(candidate.url.path).current_login(candidate, None, lock=True)

        # 这里只检查确实委托核心，不伪造真实Cookie的认证成功。
        for cookie in ('session_id=', 'session_id=synthetic'):
            calls = []

            async def genuine_authentication(candidate, db, **kwargs):
                calls.append((candidate, db, kwargs))
                raise LoginAccessError()

            candidate = scope_request(method, path, dict(active, Cookie=cookie))
            with self.monkeypatch.context() as check:
                check.setattr(adapter, 'real_current_login', genuine_authentication)
                with pytest.raises(LoginAccessError):
                    await module.current_login(candidate, None, lock=True)
            assert calls == [(candidate, None, {'lock': True})]

        # 已登记的同一闭包及仍存活的管理标记也不能用于本人确认。
        calls = []

        async def portal_authentication(candidate, db, **kwargs):
            calls.append((candidate, db, kwargs))
            raise LoginAccessError()

        portal = scope_request(*PORTAL_TARGET, active)
        with self.monkeypatch.context() as check:
            check.setattr(adapter, 'real_current_login', portal_authentication)
            with pytest.raises(LoginAccessError):
                await payroll.current_login(portal, None, lock=True)
        assert calls == [(portal, None, {'lock': True})]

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
@pytest.mark.parametrize('method,path', TARGETS)
async def test_management_paths_require_registered_identity_exact_live_token_and_no_cookie(monkeypatch, method, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch, (method, path))
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert await client.request(method, path) is None
        with pytest.raises(LoginAccessError):
            await payroll.current_login(client.captured, None, lock=True)

        invalid = [('GET', path), (method, path + '/'), (method, path + '/extra')]
        for number in ('17', '23'):
            if '/' + number in path:
                invalid += [(method, path.replace('/' + number, '/' + bad))
                            for bad in ('0', '-1', '01', '1.0')]
        for verb, invalid_path in invalid:
            with pytest.raises(LoginAccessError):
                await client.request(verb, invalid_path)
            assert client.captured.headers.get(adapter.HEADER) is None

        assert await client.request(*OLD_TARGET) is None
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured, None, lock=True)

        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request(method, path)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_portal_confirmation_never_receives_private_support_even_for_registered_identity(monkeypatch):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch, TARGETS[0])
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert not adapter._supported_target(PORTAL_TARGET)
        for headers in ({}, {adapter.HEADER: 'caller-supplied-marker'}):
            with pytest.raises(LoginAccessError):
                await client.request(*PORTAL_TARGET, headers=headers)
            assert client.captured.headers.get(adapter.HEADER) == headers.get(adapter.HEADER)
        assert await client.request(*TARGETS[0]) is None
        expired = client.captured.headers[adapter.HEADER]
        with pytest.raises(LoginAccessError):
            await client.request(*PORTAL_TARGET, headers={adapter.HEADER: expired})
        assert client.captured.headers[adapter.HEADER] == expired
    finally:
        await client.aclose()
