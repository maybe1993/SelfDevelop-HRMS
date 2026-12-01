"""旧个税样本仅两条固定POST；计件、Portal及其他模块不能借用税务标记。"""
import pytest
from httpx import URL

from app.api import attendance_schedule, attendance_settings, payroll, payroll_tax, piecework, rule_versions, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


PATHS = ('/api/v1/payroll/tax/policies', '/api/v1/payroll/tax/inputs')
OLD_TARGET = ('POST', '/api/v1/attendance/calculate')
UNSUPPORTED_TARGETS = (
    ('POST', '/api/v1/payroll/piecework/batches'),
    ('POST', '/api/v1/payroll/piecework/versions/17/review'),
    ('POST', '/api/v1/payroll/my/payslips/17/acknowledge'),
    ('POST', '/api/v1/payroll/schemes'),
    OLD_TARGET,
)


class Client:
    def __init__(self, monkeypatch, tax_path):
        self.monkeypatch, self.tax_path = monkeypatch, tax_path
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        token = request.headers.get(adapter.HEADER)
        if (method, path) == OLD_TARGET and token is not None:
            assert await scheduling.current_login(request, None, lock=True) is None
            for candidate in (request, scope_request('POST', self.tax_path, {adapter.HEADER: token})):
                with pytest.raises(LoginAccessError):
                    await payroll_tax.current_login(candidate, None, lock=True)
            return None
        if token is None:
            return await payroll_tax.current_login(request, None, lock=True)
        assert await payroll_tax.current_login(request, None, lock=True) is None
        active = {adapter.HEADER: token}
        wrong = [scope_request(method, path), scope_request(method, path, {adapter.HEADER: 'wrong-token'})]
        wrong += [scope_request(verb, path, active) for verb in ('GET', 'PUT', 'PATCH', 'DELETE')]
        wrong += [scope_request(method, path + suffix, active) for suffix in ('/', '/extra', '/17')]
        wrong += [scope_request('POST', other, active) for other in PATHS if other != path]
        wrong += [scope_request(verb, other, active) for verb, other in UNSUPPORTED_TARGETS]
        for candidate in wrong:
            with pytest.raises(LoginAccessError):
                await payroll_tax.current_login(candidate, None, lock=True)

        # 税务专用分支只安装在payroll_tax；其他已安装模块即便收到同一税路径也不接受。
        for module in (attendance_schedule, attendance_settings, payroll, rule_versions, scheduling, piecework):
            with pytest.raises(LoginAccessError):
                await module.current_login(request, None, lock=True)
        for module, candidate in (
            (piecework, scope_request(*UNSUPPORTED_TARGETS[0], active)),
            (piecework, scope_request(*UNSUPPORTED_TARGETS[1], active)),
            (payroll, scope_request(*UNSUPPORTED_TARGETS[2], active)),
        ):
            with pytest.raises(LoginAccessError):
                await module.current_login(candidate, None, lock=True)

        # 有Cookie时必须交给核心；这里只探测委托，不模拟真实登录成功。
        for cookie in ('session_id=', 'session_id=synthetic'):
            calls = []

            async def genuine_authentication(candidate, db, **kwargs):
                calls.append((candidate, db, kwargs))
                raise LoginAccessError()

            candidate = scope_request(method, path, dict(active, Cookie=cookie))
            with self.monkeypatch.context() as check:
                check.setattr(adapter, 'real_current_login', genuine_authentication)
                with pytest.raises(LoginAccessError):
                    await payroll_tax.current_login(candidate, None, lock=True)
            assert calls == [(candidate, None, {'lock': True})]

        for change in ('replaced', 'removed'):
            with self.monkeypatch.context() as check:
                if change == 'replaced':
                    check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
                else:
                    check.delitem(app.dependency_overrides, get_current_principal)
                with pytest.raises(LoginAccessError):
                    await payroll_tax.current_login(request, None, lock=True)
        return await payroll_tax.current_login(request, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('path', PATHS)
async def test_legacy_tax_posts_require_exact_live_registered_identity_and_module(monkeypatch, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch, path)
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert not adapter._supported_target(('POST', path))
        assert adapter._supported_request_target(('POST', path))
        assert await client.request('POST', path) is None
        with pytest.raises(LoginAccessError):
            await payroll_tax.current_login(client.captured, None, lock=True)
        for method, invalid in ([('GET', path)] + [('POST', path + suffix)
            for suffix in ('/', '/extra', '/17')]):
            with pytest.raises(LoginAccessError):
                await client.request(method, invalid)
            assert client.captured.headers.get(adapter.HEADER) is None
        assert await client.request(*OLD_TARGET) is None
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured, None, lock=True)
        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request('POST', path)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()
