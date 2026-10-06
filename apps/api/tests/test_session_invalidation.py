"""会话批量失效测试：RBAC 授权变更后强制下线相关用户。

服务器实测教训（2026-10-06）：管理员给 employee 角色补授 portal:access 后，
在线用户的旧会话仍缓存着空权限列表，直到重新登录才生效——违反
"权限判定以服务端为准、变更即时生效"的设计约定。
"""
import json

import pytest

from app.core.session import (
    SESSION_PREFIX,
    csrf_key,
    invalidate_session,
    invalidate_sessions_for_users,
    new_session_id,
    session_key,
    store_session,
    store_csrf,
)


class FakeRedis:
    """最小 redis.asyncio 仿制品：get/delete/scan_iter/set。"""

    def __init__(self):
        self.data: dict[str, str] = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def delete(self, *keys):
        removed = 0
        for k in keys:
            if k in self.data:
                del self.data[k]
                removed += 1
        return removed

    async def scan_iter(self, match=None, count=None):
        prefix = (match or "*").rstrip("*")
        for k in list(self.data):
            if k.startswith(prefix):
                yield k


@pytest.fixture()
def redis():
    return FakeRedis()


class TestInvalidateSessionBatch:
    @pytest.mark.asyncio
    async def test_multi_session_invalidate(self, redis):
        sids = [new_session_id() for _ in range(3)]
        for sid in sids:
            await store_session(redis, sid, {"user_id": 1}, 60)
            await store_csrf(redis, sid, "tok", 60)
        await invalidate_session(redis, *sids)
        assert not redis.data

    @pytest.mark.asyncio
    async def test_empty_args_noop(self, redis):
        await invalidate_session(redis)
        assert redis.data == {}

    @pytest.mark.asyncio
    async def test_single_still_works(self, redis):
        sid = new_session_id()
        await store_session(redis, sid, {"user_id": 1}, 60)
        await invalidate_session(redis, sid)
        assert session_key(sid) not in redis.data
        assert csrf_key(sid) not in redis.data


class TestInvalidateForUsers:
    @pytest.mark.asyncio
    async def test_only_target_users_invalidated(self, redis):
        target_sids, other_sids = [], []
        for uid, bucket in ((2, target_sids), (3, target_sids), (9, other_sids)):
            for _ in range(2):
                sid = new_session_id()
                await store_session(redis, sid, {"user_id": uid, "username": "x"}, 60)
                await store_csrf(redis, sid, "tok", 60)
                bucket.append(sid)

        n = await invalidate_sessions_for_users(redis, [2, 3])

        assert n == 4
        for sid in target_sids:
            assert session_key(sid) not in redis.data
            assert csrf_key(sid) not in redis.data
        for sid in other_sids:
            assert session_key(sid) in redis.data

    @pytest.mark.asyncio
    async def test_corrupted_payload_skipped_not_crash(self, redis):
        bad = f"{SESSION_PREFIX}corrupted"
        redis.data[bad] = "{not-json"
        good = new_session_id()
        await store_session(redis, good, {"user_id": 5}, 60)

        n = await invalidate_sessions_for_users(redis, [5])

        assert n == 1
        assert bad in redis.data  # 损坏键不误删（保持既有 load 语义）
        assert session_key(good) not in redis.data

    @pytest.mark.asyncio
    async def test_empty_user_ids_returns_zero(self, redis):
        sid = new_session_id()
        await store_session(redis, sid, {"user_id": 1}, 60)
        assert await invalidate_sessions_for_users(redis, []) == 0
        assert session_key(sid) in redis.data

    @pytest.mark.asyncio
    async def test_payload_json_roundtrip(self, redis):
        sid = new_session_id()
        await store_session(redis, sid, {"user_id": 7, "permission_codes": ["portal:access"]}, 60)
        raw = await redis.get(session_key(sid))
        assert json.loads(raw)["user_id"] == 7
