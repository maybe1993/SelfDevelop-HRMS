"""按需启用。只记录成功的日常测试调用、实际入口和角色种类。"""
from collections import defaultdict
from contextvars import ContextVar
import json
import os
import sys

import httpx
from starlette.routing import Match

_actor_kinds = ContextVar('role_evidence_actor_kinds', default=None)
_observed = defaultdict(set)
_monitor_id = 4
_original_send = None


def _record_principal(code, offset, principal):
    kinds = _actor_kinds.get()
    if kinds is not None:
        kinds.add('super' if principal.is_super else 'role')


def pytest_configure(config):
    from app.api.deps import get_current_principal
    from app.main import app
    global _original_send
    monitor = sys.monitoring
    monitor.use_tool_id(_monitor_id, 'normal business requests')
    monitor.register_callback(_monitor_id, monitor.events.PY_RETURN, _record_principal)
    monitor.set_local_events(_monitor_id, get_current_principal.__code__, monitor.events.PY_RETURN)
    _original_send = httpx.ASGITransport.handle_async_request

    async def send(transport, request):
        current = os.environ.get('PYTEST_CURRENT_TEST', '')
        if not current.endswith(' (call)') or not request.url.path.startswith('/api/v1/'):
            return await _original_send(transport, request)
        kinds = set()
        token = _actor_kinds.set(kinds)
        try:
            response = await _original_send(transport, request)
        finally:
            _actor_kinds.reset(token)
        if 200 <= response.status_code < 300:
            scope = {'type': 'http', 'method': request.method, 'path': request.url.path, 'root_path': ''}
            route = next((route.path for route in app.routes if route.matches(scope)[0] == Match.FULL), None)
            if route:
                # 本人资料入口直接读取登录信息，成功响应中明确标有该账号的角色。
                if route == '/api/v1/auth/me' and not kinds and request.headers.get('cookie'):
                    await response.aread()
                    identity = response.json()
                    if identity.get('roles') and type(identity.get('is_super')) is bool:
                        kinds.add('super' if identity['is_super'] else 'role')
                actor = next(iter(kinds)) if len(kinds) == 1 else 'unconfirmed'
                _observed[current.removesuffix(' (call)')].add((request.method, route, actor))
        return response

    httpx.ASGITransport.handle_async_request = send


def pytest_runtest_logreport(report):
    if report.when == 'call':
        rows = sorted(_observed.pop(report.nodeid, ()))
        if report.passed and rows:
            print('NORMAL_REQUEST_EVIDENCE ' + json.dumps({'test': report.nodeid, 'requests': rows}))


def pytest_unconfigure(config):
    if _original_send is not None:
        from app.api.deps import get_current_principal
        httpx.ASGITransport.handle_async_request = _original_send
        monitor = sys.monitoring
        monitor.set_local_events(_monitor_id, get_current_principal.__code__, 0)
        monitor.register_callback(_monitor_id, monitor.events.PY_RETURN, None)
        monitor.free_tool_id(_monitor_id)
