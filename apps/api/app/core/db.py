"""数据库引擎与会话。

刻意不在导入时连接数据库：本地只做静态检查/类型检查，
不启服务、不连库（用户约束：不要在本地做服务部署）。
"""
from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """惰性创建引擎（进程内单例）。"""
    global _engine
    if _engine is None:
        settings = get_settings()
        pool_options = (
            {"poolclass": NullPool}
            if settings.is_production
            else {"pool_size": 10, "max_overflow": 10}
        )
        _engine = create_async_engine(
            settings.DATABASE_URL,
            pool_pre_ping=True,      # 避免使用已断开的连接
            pool_recycle=1800,
            echo=settings.DEBUG,
            future=True,
            **pool_options,
        )
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(), expire_on_commit=False, autoflush=False
        )
    return _sessionmaker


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
