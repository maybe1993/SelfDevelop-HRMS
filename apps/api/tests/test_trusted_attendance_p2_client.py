"""仅验证旧身份样本的P2精确边界，不替代真实账号或业务等待检查。"""
import asyncio

import pytest

from app.api import attendance_settings, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


P2_TARGETS = [
    ('POST', '/api/v1/attendance/shifts'),
    ('PUT', '/api/v1/attendance/shifts/42'),
    ('DELETE', '/api/v1/attendance/shifts/42'),
    ('POST', '/api/v1/attendance/shifts/42/enable'),
    ('PUT', '/api/v1/attendance/settings/calendars/42'),
    ('PUT', '/api/v1/attendance/settings/makeup-rules/42'),
    ('PUT', '/api/v1/attendance/settings/periods/42'),
    ('POST', '/api/v1/attendance/settings/periods/42/lock'),
    ('POST', '/api/v1/attendance/settings/periods/42/unlock'),
]
INVALID_TARGETS = [
    ('PUT', '/api/v1/attendance/shifts/0'),
    ('PUT', '/api/v1/attendance/shifts/-1'),
    ('PUT', '/api/v1/attendance/shifts/01'),
    ('PUT', '/api/v1/attendance/shifts/1.0'),
    ('PUT', '/api/v1/attendance/shifts/1/extra'),
    ('PATCH', '/api/v1/attendance/shifts/1'),
    ('POST', '/api/v1/attendance/shifts/1'),
    ('PUT', '/api/v1/attendance/settings/calendars/0'),
    ('PUT', '/api/v1/attendance/settings/makeup-rules/1/extra'),
    ('POST', '/api/v1/attendance/settings/periods/1/unlock/extra'),
    ('GET', '/api/v1/attendance/settings/periods/1/lock'),
    ('DELETE', '/api/v1/attendance/settings/periods/1'),
]


def module_for(path):
    return attendance_settings if '/attendance/settings/' in path else scheduling


class EndpointClient:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.captured = None

    async def request(self, method, url, headers=None):
        self.captured = scope_request(method, url, dict(headers or {}))
        self.started.set()
        await self.release.wait()
        await module_for(url).current_login(self.captured, None, lock=True)
        return 'accepted'

    async def aclose(self):
        return None


async def finish(client, pending=None):
    client.release.set()
    if pending is not None:
        await asyncio.gather(pending, return_exceptions=True)
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize('method,path', P2_TARGETS)
async def test_p2_exact_registered_live_request_only_and_finished_token_is_rejected(monkeypatch, method, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = EndpointClient()
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    pending = asyncio.create_task(client.request(method, path))
    try:
        await asyncio.wait_for(client.started.wait(), 5)
        token = client.captured.headers[adapter.HEADER]
        module = module_for(path)
        for request in [scope_request(method, path),
                        scope_request('GET', path, {adapter.HEADER: token}),
                        scope_request(method, path + '/extra', {adapter.HEADER: token})]:
            with pytest.raises(LoginAccessError):
                await module.current_login(request, None, lock=True)
        client.release.set()
        assert await asyncio.wait_for(pending, 5) == 'accepted'
        with pytest.raises(LoginAccessError):
            await module.current_login(client.captured, None, lock=True)
    finally:
        await finish(client, pending)


@pytest.mark.asyncio
@pytest.mark.parametrize('method,path', INVALID_TARGETS)
async def test_p2_invalid_full_path_or_method_never_receives_private_token(monkeypatch, method, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = EndpointClient()
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    client.release.set()
    try:
        with pytest.raises(LoginAccessError):
            await client.request(method, path)
        assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await finish(client)


@pytest.mark.asyncio
async def test_p2_live_request_cannot_keep_unregistered_replacement_identity(monkeypatch):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = EndpointClient()
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    pending = asyncio.create_task(client.request('PUT', '/api/v1/attendance/settings/makeup-rules/42'))
    try:
        await asyncio.wait_for(client.started.wait(), 5)
        monkeypatch.setitem(app.dependency_overrides, get_current_principal, lambda: None)
        client.release.set()
        with pytest.raises(LoginAccessError):
            await asyncio.wait_for(pending, 5)
    finally:
        await finish(client, pending)


@pytest.mark.asyncio
@pytest.mark.parametrize('direction', ['old_to_p2', 'p2_to_old'])
async def test_old_and_p2_paths_cannot_exchange_live_tokens(monkeypatch, direction):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = EndpointClient()
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    old = ('POST', '/api/v1/attendance/calculate')
    new = ('PUT', '/api/v1/attendance/settings/periods/42')
    source, target = (old, new) if direction == 'old_to_p2' else (new, old)
    pending = asyncio.create_task(client.request(*source))
    try:
        await asyncio.wait_for(client.started.wait(), 5)
        token = client.captured.headers[adapter.HEADER]
        with pytest.raises(LoginAccessError):
            await module_for(target[1]).current_login(
                scope_request(*target, {adapter.HEADER: token}), None, lock=True)
        client.release.set()
        assert await asyncio.wait_for(pending, 5) == 'accepted'
    finally:
        await finish(client, pending)


@pytest.mark.asyncio
@pytest.mark.parametrize('cookie', ['session_id=synthetic', 'session_id='])
async def test_session_cookie_even_empty_always_delegates_to_core_authentication(monkeypatch, cookie):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    calls = []

    async def genuine_authentication(request, db, **kwargs):
        calls.append((request, db, kwargs))
        raise LoginAccessError()

    # 仅检查测试适配确实委托核心函数，不用假Cookie连接真实Redis，更不模拟业务认证。
    monkeypatch.setattr(adapter, 'real_current_login', genuine_authentication)
    client = EndpointClient()
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    pending = asyncio.create_task(client.request('PUT', '/api/v1/attendance/settings/calendars/42',
        headers={'Cookie': cookie}))
    try:
        await asyncio.wait_for(client.started.wait(), 5)
        assert adapter.HEADER in client.captured.headers
        assert 'session_id' in client.captured.cookies
        client.release.set()
        with pytest.raises(LoginAccessError):
            await asyncio.wait_for(pending, 5)
        assert calls == [(client.captured, None, {'lock': True})]
    finally:
        await finish(client, pending)
