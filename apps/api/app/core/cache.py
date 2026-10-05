"""Redis 客户端（会话存储、缓存、Celery broker）。

惰性连接，同 db.py：本地不连 Redis。
"""
from __future__ import annotations

from app.core.config import get_settings

_client = None


def get_redis():
    global _client
    if _client is None:
        from redis.asyncio import Redis

        settings = get_settings()
        _client = Redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            health_check_interval=30,
        )
    return _client


async def check_redis() -> str:
    """就绪探针：PING。"""
    client = get_redis()
    await client.ping()
    return "ok"


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
    _client = None