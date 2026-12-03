"""数据库引擎与会话。

刻意不在导入时连接数据库：本地只做静态检查/类型检查，
不启服务、不连库（用户约束：不要在本地做服务部署）。
"""
from __future__ import annotations

from asyncio import AbstractEventLoop, get_running_loop
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None
_service_databases: dict[AbstractEventLoop, tuple[AsyncEngine, async_sessionmaker[AsyncSession]]] = {}


def _create_engine(*, serving: bool = False) -> AsyncEngine:
    settings = get_settings()
    pool_options = (
        {"pool_size": 10, "max_overflow": 10}
        if serving or not settings.is_production
        else {"poolclass": NullPool}
    )
    return create_async_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=1800,
        echo=settings.DEBUG,
        hide_parameters=True,
        future=True,
        **pool_options,
    )


def _service_database() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]] | None:
    try:
        loop = get_running_loop()
    except RuntimeError:
        return None
    return _service_databases.get(loop)


def get_engine() -> AsyncEngine:
    """常驻服务以事件循环复用连接，生产脚本保持惰性创建及逐次连接。"""
    service = _service_database()
    if service is not None:
        return service[0]
    global _engine
    if _engine is None:
        _engine = _create_engine()
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    service = _service_database()
    if service is not None:
        return service[1]
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(), expire_on_commit=False, autoflush=False
        )
    return _sessionmaker


@asynccontextmanager
async def service_database_pool() -> AsyncGenerator[None, None]:
    """连接池跟随常驻进程的服务生命周期，最多同时持有 20 条连接。"""
    loop = get_running_loop()
    if loop in _service_databases:
        yield
        return
    engine = _create_engine(serving=True)
    sessions = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    _service_databases[loop] = (engine, sessions)
    try:
        yield
    finally:
        del _service_databases[loop]
        await engine.dispose()


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖：每个请求一个会话，异常自动回滚。"""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def check_database() -> str:
    """就绪探针：执行 SELECT 1。"""
    from sqlalchemy import text

    engine = get_engine()
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    return "ok"


async def dispose_engine() -> None:
    """优雅关闭连接池。"""
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
