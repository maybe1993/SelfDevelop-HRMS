"""旧模拟样本的十六类路径边界，不代替真实账号或实际数据库等待检查。"""
import pytest
from httpx import URL

from app.api import attendance_schedule, rule_versions, scheduling
from app.api.deps import get_current_principal
from app.core.login_access import LoginAccessError
from app.main import app
from tests import trusted_attendance_client as adapter
from tests.test_trusted_attendance_client import scope_request


TARGETS = (
    ('POST', '/api/v1/attendance/leaves'),
    ('PATCH', '/api/v1/attendance/leaves/17'),
    ('POST', '/api/v1/attendance/leave-types'),
    ('PUT', '/api/v1/attendance/leave-types/17'),
    ('DELETE', '/api/v1/attendance/leave-types/17'),
    ('POST', '/api/v1/attendance/leave-quotas/17/review'),
    ('POST', '/api/v1/attendance/leave-quotas/grant'),
    ('POST', '/api/v1/attendance/leave-quotas/calculate-annual'),
    ('POST', '/api/v1/attendance/overtime-rules'),
    ('PUT', '/api/v1/attendance/overtime-rules/17'),
    ('DELETE', '/api/v1/attendance/overtime-rules/17'),
    ('POST', '/api/v1/attendance/overtime-rules/17/enable'),
    ('POST', '/api/v1/attendance/rule-versions'),
    ('POST', '/api/v1/attendance/rule-versions/17/execution/enabled'),
    ('POST', '/api/v1/attendance/settings/overtime-cap-versions'),
    ('POST', '/api/v1/attendance/settings/overtime-cap-versions/17/action'),
)
OLD_TARGET = ('POST', '/api/v1/attendance/calculate')


def module_for(path):
    if '/rule-versions' in path or '/overtime-cap-versions' in path:
        # 上限入口复用rule_versions内的收尾函数，不给cap增加无用的认证别名。
        return rule_versions
    return scheduling if path.endswith('/calculate') else attendance_schedule


class Client:
    def __init__(self, monkeypatch, probe):
        self.monkeypatch, self.probe = monkeypatch, probe
        self.captured = None

    async def request(self, method, url, headers=None):
        path = URL(url).path
        self.captured = request = scope_request(method, path, dict(headers or {}))
        module = module_for(path)
        token = request.headers.get(adapter.HEADER)
        if token is None:
            # 非法路径或未知身份没有私有标记，必须直接委托真正认证。
            return await module.current_login(request, None, lock=True)
        active = {adapter.HEADER: token}
        assert await module.current_login(request, None, lock=True) is None

        # 即便另一method/path本身属于合法名单，也不能挪用当前标记。
        wrong = [scope_request(verb, path, active)
                 for verb in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE') if verb != method]
        wrong += [scope_request(method, path + suffix, active) for suffix in ('/', '/extra')]
        cross = OLD_TARGET if (method, path) != OLD_TARGET else self.probe
        wrong.append(scope_request(*cross, active))
        wrong.append(scope_request(method, path))
        if '/17' in path:
            wrong += [scope_request(method, path.replace('/17', '/' + bad), active)
                      for bad in ('0', '-1', '01', '1.0')]
        for candidate in wrong:
            with pytest.raises(LoginAccessError):
                await module_for(candidate.url.path).current_login(candidate, None, lock=True)

        # 有session_id的调用必须委托核心；这里只探测委托，不模拟业务认证结果。
        for cookie in ('session_id=', 'session_id=synthetic'):
            calls = []

            async def genuine_authentication(candidate, db, **kwargs):
                calls.append((candidate, db, kwargs))
                raise LoginAccessError()

            candidate = scope_request(method, path, dict(active, Cookie=cookie))
            with self.monkeypatch.context() as check:
                check.setattr(adapter, 'real_current_login', genuine_authentication)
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
async def test_leave_overtime_paths_keep_exact_live_identity_and_genuine_session_boundary(monkeypatch, method, path):
    expected = lambda: None
    monkeypatch.setitem(app.dependency_overrides, get_current_principal, expected)
    client = Client(monkeypatch, (method, path))
    adapter.install_trusted_attendance_requests(client, monkeypatch)
    adapter.register_trusted_override(client, expected)
    try:
        assert await client.request(method, path) is None
        original = client.captured
        with pytest.raises(LoginAccessError):
            await module_for(path).current_login(original, None, lock=True)

        if path.endswith('/execution/enabled'):
            assert await client.request(method, path.replace('/enabled', '/stopped')) is None
            with pytest.raises(LoginAccessError):
                await rule_versions.current_login(client.captured, None, lock=True)

        # GET、错误编号、额外后缀及非法启停词连新标记也不能获得。
        invalid = [('GET', path), (method, path + '/'), (method, path + '/extra')]
        if '/17' in path:
            invalid += [(method, path.replace('/17', '/' + bad)) for bad in ('0', '-1', '01', '1.0')]
        if '/execution/enabled' in path:
            invalid.append((method, path.replace('/enabled', '/paused')))
        for verb, invalid_path in invalid:
            with pytest.raises(LoginAccessError):
                await client.request(verb, invalid_path)
            assert client.captured.headers.get(adapter.HEADER) is None

        # 两个方向都验证新路径与原路径不能交换仍存活的标记。
        assert await client.request(*OLD_TARGET) is None
        with pytest.raises(LoginAccessError):
            await scheduling.current_login(client.captured, None, lock=True)

        with monkeypatch.context() as check:
            check.setitem(app.dependency_overrides, get_current_principal, lambda: None)
            with pytest.raises(LoginAccessError):
                await client.request(method, path)
            assert client.captured.headers.get(adapter.HEADER) is None
    finally:
        await client.aclose()
