"""核对脚本连接策略和应用服务的数据库连接上限。"""
import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.pool import NullPool

from app.core import db


@pytest.mark.asyncio
@pytest.mark.parametrize("production", [False, True])
async def test_engine_constructs_for_both_runtime_modes(monkeypatch, production):
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "get_settings", lambda: SimpleNamespace(
        DATABASE_URL="postgresql+asyncpg://isolated:isolated@127.0.0.1:1/isolated",
        is_production=production,
        DEBUG=False,
    ))
    engine = db.get_engine()
    try:
        assert isinstance(engine.pool, NullPool) is production
        assert db.get_engine() is engine
        if not production:
            assert engine.pool.size() == 10
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("production", [False, True])
async def test_live_api_lifespan_limits_concurrent_database_connections(monkeypatch, production):
    from app.main import app
    from app.services import personnel_effect_clock

    settings = db.get_settings()
    monkeypatch.setattr(db, "get_settings", lambda: SimpleNamespace(
        DATABASE_URL=settings.DATABASE_URL, is_production=production, DEBUG=False,
    ))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_sessionmaker", None)
    script_fallback = db.get_engine()

    async def idle_worker():
        await asyncio.Future()

    monkeypatch.setattr(personnel_effect_clock, "_run", idle_worker)
    ready = asyncio.Event()
    release = asyncio.Event()

    async with app.router.lifespan_context(app):
        service_engine = db.get_engine()
        assert service_engine is not script_fallback
        assert not isinstance(service_engine.pool, NullPool)
        assert db.get_sessionmaker().kw["bind"] is service_engine

        async def use_database():
            assert db.get_engine() is service_engine
            async with db.get_sessionmaker()() as session:
                assert await session.scalar(text("SELECT 1")) == 1
                if service_engine.pool.checkedout() == 20:
                    ready.set()
                await release.wait()

        tasks = [asyncio.create_task(use_database()) for _ in range(24)]
        try:
            await asyncio.wait_for(ready.wait(), timeout=20)
            assert service_engine.pool.checkedout() == 20
            assert all(not task.done() for task in tasks)
        finally:
            release.set()
            await asyncio.gather(*tasks)
        assert service_engine.pool.checkedout() == 0
    try:
        assert db.get_engine() is script_fallback
        assert service_engine.pool.checkedin() == 0
    finally:
        await db.dispose_engine()


@pytest.mark.asyncio
async def test_production_script_engine_works_in_separate_event_loops(monkeypatch):
    settings = db.get_settings()
    monkeypatch.setattr(db, "get_settings", lambda: SimpleNamespace(
        DATABASE_URL=settings.DATABASE_URL, is_production=True, DEBUG=False,
    ))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_sessionmaker", None)
    fallback = db.get_engine()
    assert isinstance(fallback.pool, NullPool)

    async def use_script_engine():
        assert db.get_engine() is fallback
        assert await db.check_database() == "ok"

    try:
        await asyncio.to_thread(lambda: asyncio.run(use_script_engine()))
        await asyncio.to_thread(lambda: asyncio.run(use_script_engine()))
    finally:
        await db.dispose_engine()


@pytest.mark.asyncio
async def test_pool_timeout_has_retryable_response_without_database_access(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.exc import TimeoutError
    from app.main import app

    async def unavailable_connection():
        raise TimeoutError("synthetic pool wait")

    monkeypatch.setitem(app.dependency_overrides, db.get_session, unavailable_connection)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://isolated") as client:
        response = await client.get("/api/v1/my/requests/page")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert response.json() == {"code": "DATABASE_BUSY", "message": "系统当前请求较多，请稍后重试。"}
