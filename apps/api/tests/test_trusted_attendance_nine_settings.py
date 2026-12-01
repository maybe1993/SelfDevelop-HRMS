"""本批九条旧模拟设置路径的限定边界，不能代替真实角色或保存验证。"""
import pytest
from starlette.requests import Request

from app.api import attendance_settings
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests.trusted_attendance_client import HEADER, install_trusted_attendance_requests, register_trusted_override


TARGETS = (
    ('POST', '/api/v1/attendance/settings/makeup-rules'),
    ('POST', '/api/v1/attendance/settings/periods'),
    ('POST', '/api/v1/attendance/settings/outing-rules'),
    ('PUT', '/api/v1/attendance/settings/outing-rules/17'),
    ('PUT', '/api/v1/attendance/settings/alert-rules/17'),
    ('PUT', '/api/v1/attendance/settings/compliances/17'),
    ('PUT', '/api/v1/attendance/settings/comprehensive-hours/17'),
    ('POST', '/api/v1/attendance/settings/comprehensive-hours/17/enable'),
    ('POST', '/api/v1/attendance/settings/exempts'),
)


def make_request(method, path, headers=None):
    return Request(dict(type='http', method=method, scheme='https', server=('scope.test', 443),
        path=path, query_string=b'', headers=[
            (key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]))


class Client:
    captured = None

    async def request(self, method, path, headers=None):
        self.captured = make_request(method, path, dict(headers or {}))
        active = {HEADER: self.captured.headers[HEADER]}
        other_method, other_path = next(target for target in TARGETS if target != (method, path))
        wrong = [
            make_request('GET', path, active),
            make_request('DELETE', path, active),
            make_request(method, path + '/', active),
            make_request(method, path + '/extra', active),
            make_request(other_method, other_path, active),
            make_request(method, path, dict(active, Cookie='session_id=')),
            make_request(method, path),
        ]
        if '/17' in path:
            wrong.extend([make_request(method, path.replace('/17', '/0'), active),
                          make_request(method, path.replace('/17', '/-1'), active)])
        for request in wrong:
            with pytest.raises(LoginAccessError):
                await attendance_settings.current_login(request, None, lock=True)
        return await attendance_settings.current_login(self.captured, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('method,path', TARGETS)
async def test_nine_settings_paths_require_exact_active_binding_and_real_session_remains_protected(monkeypatch, method, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client()
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, expected)
    try:
        assert await client.request(method, path) is None
        with pytest.raises(LoginAccessError):
            await attendance_settings.current_login(client.captured, None, lock=True)
    finally:
        await client.aclose()
