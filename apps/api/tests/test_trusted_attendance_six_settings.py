"""六个剩余设置旧模拟路径的边界；不替代真实设置保存和等待收权检查。"""
import pytest
from starlette.requests import Request

from app.api import attendance_settings
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests.trusted_attendance_client import HEADER, install_trusted_attendance_requests, register_trusted_override


TARGETS = (
    ('POST', '/api/v1/attendance/settings/calendars'),
    ('PUT', '/api/v1/attendance/settings/punch-methods/17'),
    ('POST', '/api/v1/attendance/settings/groups'),
    ('PUT', '/api/v1/attendance/settings/groups/17'),
    ('PUT', '/api/v1/attendance/settings/exempts/17'),
    ('DELETE', '/api/v1/attendance/settings/exempts/17'),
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
            make_request('PUT' if method == 'DELETE' else 'DELETE', path, active),
            make_request(method, path + '/', active),
            make_request(method, path + '/extra', active),
            make_request(other_method, other_path, active),
            make_request(method, path, dict(active, Cookie='session_id=')),
            make_request(method, path),
        ]
        if path.endswith('/17'):
            wrong.extend([make_request(method, path[:-3] + '/0', active),
                          make_request(method, path[:-3] + '/-1', active)])
        for request in wrong:
            with pytest.raises(LoginAccessError):
                await attendance_settings.current_login(request, None, lock=True)
        return await attendance_settings.current_login(self.captured, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('method,path', TARGETS)
async def test_six_settings_trusted_paths_keep_exact_method_id_token_and_real_cookie_boundary(monkeypatch, method, path):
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
