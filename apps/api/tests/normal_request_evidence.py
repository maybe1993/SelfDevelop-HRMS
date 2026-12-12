"""服务器测试可选汇总。仅统计已通过用例中的入口模板、角色类型及结果分类。"""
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
_summary_only = False
_complete = defaultdict(set)
_pending = {}


def pytest_addoption(parser):
    parser.addoption('--hrms-role-summary', action='store_true', help='仅汇总已通过用例的角色和入口，不记请求内容')


def _outcome(status):
    if 200 <= status < 300:
        return 'accepted'
    return {401: 'unauthenticated', 403: 'forbidden', 404: 'not_found', 409: 'conflict'}.get(status)



def _record_principal(code, offset, principal):
    kinds = _actor_kinds.get()
    if kinds is not None:
        kinds.add('super' if principal.is_super else 'role')


def pytest_configure(config):
    from app.api.deps import get_current_principal
    from app.main import app
    global _original_send, _summary_only
    _summary_only = config.getoption('--hrms-role-summary')
    _observed.clear()
    _pending.clear()
    _complete.clear()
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
        outcome = _outcome(response.status_code)
        if outcome == 'accepted' or (_summary_only and outcome):
            scope = {'type': 'http', 'method': request.method, 'path': request.url.path, 'root_path': ''}
            route = next((route.path for route in app.routes if route.matches(scope)[0] == Match.FULL), None)
            if route:
                actor = next(iter(kinds)) if len(kinds) == 1 else 'unconfirmed'
                fields = (request.method, route, actor)
                _observed[current.removesuffix(' (call)')].add((*fields, outcome) if _summary_only else fields)
        return response

    httpx.ASGITransport.handle_async_request = send


def pytest_runtest_logreport(report):
    if _summary_only:
        if report.when == 'call' and report.passed:
            _pending[report.nodeid] = _observed.pop(report.nodeid, set())
        if report.when == 'teardown':
            rows = _pending.pop(report.nodeid, set())
            _observed.pop(report.nodeid, None)
            if report.passed:
                for method, path, actor, outcome in rows:
                    _complete[(method, path)].add((actor, outcome))
        return
    if report.when == 'call':
        rows = sorted(_observed.pop(report.nodeid, ()))
        if report.passed and rows:
            print('NORMAL_REQUEST_EVIDENCE ' + json.dumps({'test': report.nodeid, 'requests': rows}))


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _summary_only:
        return
    from app.main import app
    routes = sorted({(method, route.path) for route in app.routes
                     if getattr(route, 'path', '').startswith('/api/v1/')
                     for method in (getattr(route, 'methods', None) or ())})
    for method, path in routes:
        # 未识别的身份、超级管理员与普通角色分开。404 本身不能证明正确拒绝。
        row = dict(method=method, path=path, outcomes=sorted(_complete.get((method, path), ())))
        terminalreporter.write_line('ROLE_OPERATION ' + json.dumps(row, separators=(',', ':')))
    terminalreporter.write_line('ROLE_OPERATION_COUNT ' + str(len(routes)))


def pytest_unconfigure(config):
    if _original_send is not None:
        from app.api.deps import get_current_principal
        httpx.ASGITransport.handle_async_request = _original_send
        monitor = sys.monitoring
        monitor.set_local_events(_monitor_id, get_current_principal.__code__, 0)
        monitor.register_callback(_monitor_id, monitor.events.PY_RETURN, None)
        monitor.free_tool_id(_monitor_id)
