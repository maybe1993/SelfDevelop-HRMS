"""四个新增设置旧模拟路径边界；不替代维护占表或真实角色检查。"""
import pytest
from starlette.requests import Request

from app.api import attendance_settings
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests.trusted_attendance_client import HEADER, install_trusted_attendance_requests, register_trusted_override


PATHS = (
    '/api/v1/attendance/settings/punch-methods',
    '/api/v1/attendance/settings/alert-rules',
    '/api/v1/attendance/settings/compliances',
    '/api/v1/attendance/settings/comprehensive-hours',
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
        wrong = [
            *(make_request(other, path, active) for other in ('GET', 'PUT', 'DELETE')),
            make_request('POST', path + '/', active),
            make_request('POST', path + '/17', active),
            make_request('POST', path + '/extra', active),
            make_request('POST', next(other for other in PATHS if other != path), active),
            make_request('POST', path, dict(active, Cookie='session_id=')),
            make_request('POST', path),
        ]
        for request in wrong:
            with pytest.raises(LoginAccessError):
                await attendance_settings.current_login(request, None, lock=True)
        return await attendance_settings.current_login(self.captured, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('path', PATHS)
async def test_four_creation_paths_require_exact_post_live_token_and_no_session_cookie(monkeypatch, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client()
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, expected)
    try:
        assert await client.request('POST', path) is None
        with pytest.raises(LoginAccessError):
            await attendance_settings.current_login(client.captured, None, lock=True)
    finally:
        await client.aclose()
