"""仅供旧 sample 身份矩阵使用；真实 Cookie 客户端不得安装此适配。"""
from uuid import uuid4

from httpx import Headers, URL

from app.api.deps import get_current_principal
from app.core.login_access import current_login as real_current_login
from app.main import app


HEADER = 'X-HRMS-Trusted-Attendance-Test'
TARGETS = {
    ('POST', '/api/v1/attendance/schedule/assign'),
    ('POST', '/api/v1/attendance/schedule/cycle'),
    ('DELETE', '/api/v1/attendance/schedule'),
    ('POST', '/api/v1/attendance/monthly-report/generate'),
    ('POST', '/api/v1/attendance/calculate'),
}


def install_trusted_attendance_requests(client, monkeypatch, expected_override):
    """身份函数必须仍是 sample 原闭包；并发请求各自持有并注销独立标记。"""
    from app.api import attendance_schedule, scheduling

    live = {}
    original_request = client.request
    original_close = client.aclose

    async def dispatch(request, db, **kwargs):
        identity = (request.method.upper(), request.url.path)
        token = request.headers.get(HEADER)
        if (identity in TARGETS and live.get(token) == identity
                and app.dependency_overrides.get(get_current_principal) is expected_override):
            return None
        # 永远委托核心原函数，不把另一个请求的临时替代当作原认证。
        return await real_current_login(request, db, **kwargs)

    monkeypatch.setattr(attendance_schedule, 'current_login', dispatch, raising=False)
    monkeypatch.setattr(scheduling, 'current_login', dispatch, raising=False)

    async def request(method, url, **kwargs):
        identity = (method.upper(), URL(str(url)).path)
        if (identity not in TARGETS
                or app.dependency_overrides.get(get_current_principal) is not expected_override):
            return await original_request(method, url, **kwargs)
        token = uuid4().hex
        headers = Headers(kwargs.get('headers'))
        headers[HEADER] = token
        kwargs['headers'] = headers
        live[token] = identity
        try:
            return await original_request(method, url, **kwargs)
        finally:
            live.pop(token, None)

    async def close():
        try:
            return await original_close()
        finally:
            live.clear()

    monkeypatch.setattr(client, 'request', request)
    monkeypatch.setattr(client, 'aclose', close)
