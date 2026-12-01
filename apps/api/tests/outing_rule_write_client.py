"""旧独立事务样本的合法HR请求准备；不替换认证或跳过生产校验。"""
import pytest_asyncio
from fastapi import Request
from sqlalchemy import text

from app.api.deps import get_current_principal
from app.core.db import get_session
from app.main import app
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401


@pytest_asyncio.fixture
async def hr_rule_client(accounts, monkeypatch):
    s = accounts
    # 必须在accounts恢复原依赖之前撤掉本批连接观察，避免遗留关闭的会话工厂。
    with monkeypatch.context() as scoped:
        async def prepare(rule_id, pids, started):
            admin, response = await s.login(is_admin=True)
            assert response.status_code == 200
            response = await patch_role(admin, s.rid, dict(
                permission_codes=['attendance:read', 'attendance:write'], data_scope_type='company'))
            assert response.status_code == 200
            worker, response = await s.login()
            assert response.status_code == 200
            assert worker.cookies.get('session_id') and worker.headers.get('X-CSRF-Token')
            response = await worker.get('/api/v1/auth/me')
            assert response.status_code == 200
            current = response.json()
            assert current['user_id'] == s.uid and not current['is_super']
            assert current['data_scope_unrestricted']
            assert set(current['permissions']) == {'attendance:read', 'attendance:write'}
            assert get_current_principal not in app.dependency_overrides
            path = f'/api/v1/attendance/settings/outing-rules/{rule_id}'

            async def observed_session(request: Request):
                async with s.factory() as db:
                    try:
                        if request.method == 'PUT' and request.url.path == path:
                            # 这是实际PUT使用的同一个DbSession，不是请求外围空事务。
                            pids['second'] = await db.scalar(text('select pg_backend_pid()'))
                            started.set()
                        yield db
                        await db.commit()
                    except BaseException:
                        await db.rollback()
                        raise

            scoped.setitem(app.dependency_overrides, get_session, observed_session)
            return worker, path

        yield prepare
