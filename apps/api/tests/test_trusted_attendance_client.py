"""旧身份矩阵适配的并发边界，不替代真实账号或数据库等待检查。"""
import asyncio

import pytest
from starlette.requests import Request

from app.api import attendance_schedule, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests.trusted_attendance_client import HEADER, install_trusted_attendance_requests, register_trusted_override


def scope_request(method, path, headers=None):
    return Request(dict(type='http', method=method, scheme='https', server=('scope.test', 443),
                        path=path, query_string=b'', headers=[
                            (key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]))


class Client:
    def __init__(self):
        self.started = {path: asyncio.Event() for path in (
            '/api/v1/attendance/schedule/assign', '/api/v1/attendance/calculate')}
        self.release = {path: asyncio.Event() for path in self.started}
        self.captured = {}
        self.raise_after_check = False

    async def request(self, method, url, headers=None):
        request = scope_request(method, url, dict(headers or {}))
        self.captured[url] = request
        self.started[url].set()
        await self.release[url].wait()
        module = scheduling if url.endswith('/calculate') else attendance_schedule
        await module.current_login(request, None, lock=True)
        if self.raise_after_check:
            raise RuntimeError('合成请求失败，仍应注销本次标记')
        return 'accepted'

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_trusted_requests_keep_independent_concurrent_tokens_and_never_admit_unmarked_request(monkeypatch):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client()
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, expected)
    assign, calculate = client.started
    first = asyncio.create_task(client.request('POST', assign))
    second = asyncio.create_task(client.request('POST', calculate))
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in client.started.values())), 5)
        assert client.captured[assign].headers[HEADER] != client.captured[calculate].headers[HEADER]
        # 两个模拟请求仍在等待时，没有私有标记的其他请求必须走真实认证。
        with pytest.raises(LoginAccessError):
            await attendance_schedule.current_login(scope_request('POST', assign), None, lock=True)
        token = client.captured[assign].headers[HEADER]
        for request in (scope_request('GET', assign, {HEADER: token}),
                        scope_request('POST', '/api/v1/attendance/other', {HEADER: token}),
                        scope_request('POST', calculate, {HEADER: token})):
            with pytest.raises(LoginAccessError):
                await scheduling.current_login(request, None, lock=True)
        client.release[assign].set()
        assert await asyncio.wait_for(first, 5) == 'accepted'
        assert not second.done()
        # 已结束请求的标记失活，另一模拟请求的标记仍须有效。
        with pytest.raises(LoginAccessError):
            await attendance_schedule.current_login(client.captured[assign], None, lock=True)
        client.release[calculate].set()
        assert await asyncio.wait_for(second, 5) == 'accepted'
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured[calculate], None, lock=True)
    finally:
        for event in client.release.values():
            event.set()
        await asyncio.gather(first, second, return_exceptions=True)
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ('removed', 'replaced'))
async def test_trusted_token_cannot_survive_changed_principal_override(monkeypatch, change):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client()
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, expected)
    path = '/api/v1/attendance/calculate'
    pending = asyncio.create_task(client.request('POST', path))
    try:
        await asyncio.wait_for(client.started[path].wait(), 5)
        if change == 'removed':
            app.dependency_overrides.pop(get_current_principal)
        else:
            app.dependency_overrides[get_current_principal] = lambda: None
        client.release[path].set()
        with pytest.raises(LoginAccessError):
            await asyncio.wait_for(pending, 5)
    finally:
        client.release[path].set()
        await asyncio.gather(pending, return_exceptions=True)
        await client.aclose()


@pytest.mark.asyncio
async def test_failed_trusted_request_removes_token_and_wrong_method_or_path_never_bypass(monkeypatch):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client()
    client.raise_after_check = True
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, expected)
    path = '/api/v1/attendance/calculate'
    client.release[path].set()
    with pytest.raises(RuntimeError):
        await client.request('POST', path)
    captured = client.captured[path]
    for request in (captured, scope_request('GET', path, {HEADER: captured.headers[HEADER]}),
                    scope_request('POST', '/api/v1/attendance/other', {HEADER: captured.headers[HEADER]})):
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(request, None, lock=True)
    await client.aclose()


@pytest.mark.asyncio
async def test_explicit_second_closure_requires_own_live_token_and_unmarked_requests_stay_real(monkeypatch):
    first_identity = lambda: None
    second_identity = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, first_identity)
    client = Client()
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, first_identity)
    register_trusted_override(client, second_identity)
    app.dependency_overrides[get_current_principal] = second_identity
    path = '/api/v1/attendance/calculate'
    pending = asyncio.create_task(client.request('POST', path))
    try:
        await asyncio.wait_for(client.started[path].wait(), 5)
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(scope_request('POST', path), None, lock=True)
        client.release[path].set()
        assert await asyncio.wait_for(pending, 5) == 'accepted'
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured[path], None, lock=True)
    finally:
        client.release[path].set()
        await asyncio.gather(pending, return_exceptions=True)
        await client.aclose()
