"""真实依赖下构造两种连接池；不建立数据库连接。"""
from types import SimpleNamespace

import pytest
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
