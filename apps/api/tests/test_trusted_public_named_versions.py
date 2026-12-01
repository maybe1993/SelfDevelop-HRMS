"""公出豁免旧样本十路径：只由rule_versions分发，其他模块及真实Cookie不借用。"""
import pytest
from httpx import URL

from app.api import attendance_schedule, attendance_settings, payroll, payroll_tax, piecework, rbac, rule_versions, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


PATHS = (
    '/api/v1/attendance/public-outing-rule-versions',
    '/api/v1/attendance/exempt-review-versions',
    '/api/v1/attendance/outing-execution',
    '/api/v1/attendance/trip-execution',
    '/api/v1/attendance/exempt-execution',
    '/api/v1/attendance/public-attendance',
    '/api/v1/attendance/outing-execution/17/actions',
    '/api/v1/attendance/trip-execution/17/actions',
    '/api/v1/attendance/exempt-execution/17/actions',
    '/api/v1/attendance/public-attendance/17/actions',
)
OLD_TARGET = ('POST', '/api/v1/attendance/calculate')
OTHER_LIVE_TARGETS = (
    (OLD_TARGET, scheduling),
    (('POST', '/api/v1/payroll/tax/policies'), payroll_tax),
    (('POST', '/api/v1/rbac/roles'), rbac),
    (('POST', '/api/v1/attendance/settings/overlap-versions'), rule_versions),
)
FOREIGN_TARGETS = (
    OLD_TARGET,
    ('POST', '/api/v1/payroll/tax/policies'),
    ('POST', '/api/v1/payroll/tax/inputs'),
    ('POST', '/api/v1/rbac/roles'),
    ('POST', '/api/v1/payroll/piecework/batches'),
    ('POST', '/api/v1/payroll/piecework/versions/17/review'),
    ('POST', '/api/v1/payroll/my/payslips/17/acknowledge'),
    ('POST', '/api/v1/attendance/settings/overlap-versions'),
)


class Client:
    def __init__(self, monkeypatch, public_path):
        self.monkeypatch, self.public_path = monkeypatch, public_path
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        token = request.headers.get(adapter.HEADER)
        other_module = next((module for identity, module in OTHER_LIVE_TARGETS if identity == (method, path)), None)
        if other_module is not None and token is not None:
            assert await other_module.current_login(request, None, lock=True) is None
            with pytest.raises(LoginAccessError):
                await rule_versions.current_login(scope_request('POST', self.public_path,
                    {adapter.HEADER: token}), None, lock=True)
            return None
        if token is None:
            return await rule_versions.current_login(request, None, lock=True)
        assert await rule_versions.current_login(request, None, lock=True) is None
        active = {adapter.HEADER: token}
        wrong = [scope_request(method, path), scope_request(method, path, {adapter.HEADER: 'wrong-token'})]
        wrong += [scope_request(verb, path, active) for verb in ('GET', 'PUT', 'PATCH', 'DELETE')]
        wrong += [scope_request(method, path + suffix, active) for suffix in ('/', '/extra')]
        wrong += [scope_request('POST', other, active) for other in PATHS if other != path]
        wrong += [scope_request(verb, other, active) for verb, other in FOREIGN_TARGETS]
        if '/17/' in path:
            wrong += [scope_request(method, path.replace('/17/', '/' + bad + '/'), active)
                      for bad in ('0', '-1', '01', '1.0')]
        for candidate in wrong:
            with pytest.raises(LoginAccessError):
                await rule_versions.current_login(candidate, None, lock=True)

        # 所有其他已安装分支即使收到相同公出路径，也不能借用仍有效的公出标记。
        for module in (attendance_schedule, attendance_settings, scheduling, payroll, payroll_tax, rbac, piecework):
            with pytest.raises(LoginAccessError):
                await module.current_login(request, None, lock=True)
        for module, candidate in (
            (payroll_tax, scope_request(*FOREIGN_TARGETS[1], active)),
            (rbac, scope_request(*FOREIGN_TARGETS[3], active)),
            (piecework, scope_request(*FOREIGN_TARGETS[4], active)),
            (payroll, scope_request(*FOREIGN_TARGETS[6], active)),
        ):
            with pytest.raises(LoginAccessError):
                await module.current_login(candidate, None, lock=True)

        for cookie in ('session_id=', 'session_id=synthetic'):
            calls = []

            async def genuine_authentication(candidate, db, **kwargs):
                calls.append((candidate, db, kwargs))
                raise LoginAccessError()

            candidate = scope_request(method, path, dict(active, Cookie=cookie))
            with self.monkeypatch.context() as check:
                check.setattr(adapter, 'real_current_login', genuine_authentication)
                with pytest.raises(LoginAccessError):
                    await rule_versions.current_login(candidate, None, lock=True)
            assert calls == [(candidate, None, {'lock': True})]

        for change in ('replaced', 'removed'):
            with self.monkeypatch.context() as check:
                if change == 'replaced':
                    check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
                else:
                    check.delitem(app.dependency_overrides, get_current_principal)
                with pytest.raises(LoginAccessError):
                    await rule_versions.current_login(request, None, lock=True)
        return await rule_versions.current_login(request, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('path', PATHS)
async def test_public_named_path_requires_exact_module_live_identity_and_no_cookie(monkeypatch, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch, path)
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert adapter._public_named_target(('POST', path))
        assert not adapter._supported_target(('POST', path))
        assert adapter._supported_request_target(('POST', path))
        assert await client.request('POST', path) is None
        with pytest.raises(LoginAccessError):
            await rule_versions.current_login(client.captured, None, lock=True)
        invalid = [('GET', path), ('POST', path + '/'), ('POST', path + '/extra')]
        if '/17/' in path:
            invalid += [('POST', path.replace('/17/', '/' + bad + '/')) for bad in ('0', '-1', '01', '1.0')]
        for verb, invalid_path in invalid:
            with pytest.raises(LoginAccessError):
                await client.request(verb, invalid_path)
            assert client.captured.headers.get(adapter.HEADER) is None
        for target, module in OTHER_LIVE_TARGETS:
            assert await client.request(*target) is None
            with pytest.raises(LoginAccessError):
                await module.current_login(client.captured, None, lock=True)
        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request('POST', path)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()
