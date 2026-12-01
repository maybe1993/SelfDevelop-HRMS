"""旧模拟样本的排班限制及预警十路径边界；不替代真实登录等待检查。"""
import pytest
from httpx import URL

from app.api import rule_versions, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


TARGETS = (('POST', '/api/v1/attendance/settings/calendar-restriction-versions'), ('POST', '/api/v1/attendance/settings/calendar-restriction-versions/17/action'), ('POST', '/api/v1/attendance/settings/edit-window-versions'), ('POST', '/api/v1/attendance/settings/edit-window-versions/17/action'), ('POST', '/api/v1/attendance/settings/overlap-versions'), ('POST', '/api/v1/attendance/settings/overlap-versions/17/action'), ('POST', '/api/v1/attendance/settings/period-warning-versions'), ('POST', '/api/v1/attendance/settings/period-warning-versions/17/action'), ('POST', '/api/v1/attendance/settings/weekly-warning-versions'), ('POST', '/api/v1/attendance/settings/weekly-warning-versions/17/action'))

OLD_TARGET = ('POST', '/api/v1/attendance/calculate')


def module_for(path):
    if path == OLD_TARGET[1]:
        return scheduling
    return rule_versions


class Client:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        module = module_for(path)
        token = request.headers.get(adapter.HEADER)
        if token is None:
            return await module.current_login(request, None, lock=True)
        assert await module.current_login(request, None, lock=True) is None
        active = {adapter.HEADER: token}
        wrong = [scope_request(other, path, active) for other in ('GET', 'PUT', 'PATCH', 'DELETE', 'OPTIONS')]
        wrong += [scope_request(method, path + suffix, active) for suffix in ('/', '/extra')]
        wrong += [scope_request(*other, active) for other in (*TARGETS, OLD_TARGET)
                  if other != (method, path)]
        wrong += [scope_request(method, path), scope_request(method, path, {adapter.HEADER: 'unknown'}),
                  scope_request('POST', '/api/v1/my/requests', active),
                  scope_request('POST', '/api/v1/rbac/roles', active),
                  scope_request('POST', '/api/v1/payroll/tax/policies', active)]
        if '/17/' in path:
            wrong += [scope_request(method, path.replace('/17/', '/' + value + '/'), active)
                      for value in ('0', '-1', '01', '1.0')]
        for candidate in wrong:
            with pytest.raises(LoginAccessError):
                await module_for(candidate.url.path).current_login(candidate, None, lock=True)
        # 任意包含session_id的请求都必须委托真正认证；此处只检查委托，不伪造业务登录。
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
@pytest.mark.parametrize('method,path', TARGETS)
async def test_schedule_named_requires_exact_live_identity_and_real_cookie_delegation(monkeypatch, method, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch)
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert await client.request(method, path) is None
        with pytest.raises(LoginAccessError):
            await module_for(path).current_login(client.captured, None, lock=True)
        invalid = [('GET', path), ('PUT', path), ('PATCH', path), ('DELETE', path),
                   (method, path + '/'), (method, path + '/extra')]
        invalid += [('POST', base + suffix) for base in ('/api/v1/attendance/settings/calendar-restriction-versions', '/api/v1/attendance/settings/edit-window-versions', '/api/v1/attendance/settings/overlap-versions', '/api/v1/attendance/settings/period-warning-versions', '/api/v1/attendance/settings/weekly-warning-versions')
                    for suffix in ('/preview', '/17/paused', '/17/enable')]
        if '/17/' in path:
            invalid += [(method, path.replace('/17/', '/' + value + '/'))
                        for value in ('0', '-1', '01', '1.0')]
        for verb, invalid_path in invalid:
            with pytest.raises(LoginAccessError):
                await client.request(verb, invalid_path)
            assert client.captured.headers.get(adapter.HEADER) is None
        # 原有重算请求也不能借用新路径标记，反向同样检查。
        assert await client.request(*OLD_TARGET) is None
        original = client.captured
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(original, None, lock=True)
        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request(method, path)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()
