"""仅检查新增三条旧模拟取消路径边界，不代替真实取消及角色等待验收。"""
import pytest
from starlette.requests import Request

from app.api import scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests.trusted_attendance_client import HEADER, install_trusted_attendance_requests, register_trusted_override


PATHS = (
    '/api/v1/attendance/punch-records/17/revoke-makeup',
    '/api/v1/attendance/overtime-records/17/cancel',
    '/api/v1/attendance/public-outing-records/17/cancel',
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
        wrong_requests = [
            make_request('GET', path, active),
            make_request('POST', path.replace('/17/', '/0/'), active),
            make_request('POST', path.replace('/17/', '/-1/'), active),
            make_request('POST', path + '/', active),
            make_request('POST', path + '/extra', active),
            make_request('POST', next(other for other in PATHS if other != path), active),
            # 有真实会话 Cookie 的请求不能靠旧模拟标记通过；空值使核心在读库前拒绝。
            make_request('POST', path, dict(active, Cookie='session_id=')),
            make_request('POST', path),
        ]
        for request in wrong_requests:
            with pytest.raises(LoginAccessError):
                await scheduling.current_login(request, None, lock=True)
        return await scheduling.current_login(self.captured, None, lock=True)

    async def aclose(self):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize('path', PATHS)
async def test_cancel_trusted_path_requires_exact_post_positive_id_live_binding_and_no_session_cookie(monkeypatch, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client()
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, expected)
    try:
        assert await client.request('POST', path) is None
        # 成功返回后本次标记即失活，不能重放。
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured, None, lock=True)
    finally:
        await client.aclose()
