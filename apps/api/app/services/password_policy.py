"""只在设置新密码时核对公司要求，已有账号按原密码登录。"""
from typing import TypedDict
from unicodedata import category

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.password_policy import PasswordPolicy


class PolicyState(TypedDict):
    enabled: bool
    min_length: int
    min_types: int
    version: int


async def read_policy(db: AsyncSession) -> PolicyState:
    row = await db.get(PasswordPolicy, 1, populate_existing=True)
    if row is None:
        return dict(enabled=False, min_length=8, min_types=2, version=0)
    return dict(enabled=row.enabled, min_length=row.min_length, min_types=row.min_types, version=row.version)


async def lock_policy(db: AsyncSession, *, writing: bool = False) -> None:
    # 首次设置时表可为空，读写也要按同一顺序排队。不同账号设置密码可并行。
    lock = func.pg_advisory_xact_lock if writing else func.pg_advisory_xact_lock_shared
    await db.execute(select(lock(func.hashtext('hrms:password-policy'))))


async def check_password(db: AsyncSession, value: str) -> None:
    from app.api.auth import ApiError

    if len(value.encode('utf-8')) > 72:
        raise ApiError('PASSWORD_TOO_LONG', '密码太长，请减少字符数后再试。', 422)
    policy = await read_policy(db)
    if not policy['enabled']:
        return

    kinds = sum((
        any(c.isdecimal() for c in value),
        any(c.isupper() for c in value),
        any(c.islower() for c in value),
        any(category(c)[0] in ('P', 'S') for c in value),
    ))
    min_length = policy['min_length']
    min_types = policy['min_types']
    if len(value) < min_length or kinds < min_types:
        raise ApiError(
            'PASSWORD_COMPANY_RULE',
            f'请使用至少 {min_length} 位密码，数字、大写字母、小写字母、符号至少包含 {min_types} 类。',
            422,
        )
