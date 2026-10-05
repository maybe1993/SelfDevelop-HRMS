"""认证安全测试：密码哈希、锁定策略、防枚举。

对应 docs/design/rbac-and-security-design.md §2 / §10。
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import (
    GENERIC_LOGIN_ERROR,
    LOCK_DURATION,
    MAX_FAILED_ATTEMPTS,
    LockoutState,
    hash_password,
    is_locked,
    register_failure,
    register_success,
    remaining_lock_seconds,
    verify_password,
)


class TestPasswordHashing:
    def test_hash_and_verify_roundtrip(self):
        h = hash_password("Str0ng-Passw0rd!")
        assert verify_password(h, "Str0ng-Passw0rd!") is True

    def test_wrong_password_rejected(self):
        h = hash_password("Str0ng-Passw0rd!")
        assert verify_password(h, "wrong-password") is False

    def test_hash_is_salted(self):
        """相同密码两次哈希应不同（盐值随机），防止彩虹表。"""
        assert hash_password("same") != hash_password("same")

    def test_hash_not_contain_plaintext(self):
        assert "mypassword" not in hash_password("mypassword")

    def test_oversized_password_rejected(self):
        """Argon2 会静默截断 72 字节，超长密码必须显式拒绝，
        否则不同密码可能因截断而等价。"""
        with pytest.raises(ValueError):
            hash_password("x" * 73)

    def test_exactly_72_bytes_allowed(self):
        assert verify_password(hash_password("x" * 72), "x" * 72) is True

    def test_corrupt_hash_returns_false_not_raise(self):
        """哈希损坏时返回 False，不得抛异常（避免 500 泄露内部错误）。"""
        assert verify_password("not-a-valid-hash", "anything") is False


class TestLockoutPolicy:
    def test_not_locked_before_threshold(self):
        state = LockoutState(failed_attempts=1, locked_until=None)
        assert is_locked(state) is False

    def test_never_locked_when_until_is_none(self):
        assert is_locked(LockoutState(failed_attempts=99, locked_until=None)) is False

    def test_locked_when_until_in_future(self):
        future = datetime.now(timezone.utc) + timedelta(minutes=5)
        assert is_locked(LockoutState(failed_attempts=5, locked_until=future)) is True

    def test_not_locked_when_until_in_past(self):
        past = datetime.now(timezone.utc) - timedelta(minutes=1)
        assert is_locked(LockoutState(failed_attempts=5, locked_until=past)) is False

    def test_naive_datetime_treated_as_utc(self):
        """服务器时区差异不应导致锁定判断错误。"""
        naive_future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
        assert is_locked(LockoutState(failed_attempts=5, locked_until=naive_future)) is True

    def test_register_failure_below_threshold_no_lock(self):
        attempts, until = register_failure(0)
        assert attempts == 1 and until is None

    def test_register_failure_hits_threshold_locks(self):
        attempts, until = register_failure(MAX_FAILED_ATTEMPTS - 1)
        assert attempts == MAX_FAILED_ATTEMPTS
        assert until is not None
        assert until > datetime.now(timezone.utc)

    def test_lock_duration_is_15_minutes(self):
        assert LOCK_DURATION == timedelta(minutes=15)

    def test_remaining_seconds_positive_when_locked(self):
        future = datetime.now(timezone.utc) + timedelta(minutes=10)
        secs = remaining_lock_seconds(LockoutState(5, future))
        assert 500 < secs <= 600

    def test_remaining_seconds_zero_when_unlocked(self):
        assert remaining_lock_seconds(LockoutState(0, None)) == 0

    def test_success_resets_counter(self):
        assert register_success() == (0, None)


class TestEnumerationPrevention:
    def test_generic_message(self):
        """必须无法从提示区分"用户不存在"与"密码错误"（防枚举）。"""
        assert GENERIC_LOGIN_ERROR == "用户名或密码错误"
        assert "不存在" not in GENERIC_LOGIN_ERROR
        assert "错误" not in GENERIC_LOGIN_ERROR.replace("密码错误", "")