"""应用配置。

所有敏感项仅从环境变量读取，绝不提供默认值（缺失即启动失败），
避免因默认值泄露或误连到非预期环境。
"""
from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- 应用 ---
    APP_NAME: str = "自研人事管理系统"
    APP_ENV: str = Field(default="development")
    DEBUG: bool = False

    # --- 服务器 ---
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    API_PREFIX: str = "/api"

    # --- 数据库 ---
    # 无默认值：未配置时必须报错，避免误用 SQLite 或连错库
    DATABASE_URL: str = Field(..., description="PostgreSQL 异步连接串")

    # --- Redis ---
    REDIS_URL: str = Field(..., description="Redis 连接串，含口令")

    # --- 安全 ---
    SECRET_KEY: str = Field(..., min_length=32, description="会话签名密钥")
    CSRF_SECRET: str = Field(..., min_length=32)
    SESSION_TTL_SECONDS: int = 8 * 3600
    SESSION_ABSOLUTE_TTL: int = 12 * 3600
    COOKIE_SECURE: bool = True
    COOKIE_SAMESITE: str = "Lax"
    # 允许的前端来源（CSRF Origin 校验用），不得使用前缀匹配
    CORS_ORIGINS: list[str] = Field(default_factory=list)
    ALLOWED_HOSTS: list[str] = Field(default_factory=list)

    # --- 外部考勤导入（预留）---
    ATTENDANCE_IMPORT_ENABLED: bool = False
    ATTENDANCE_IMPORT_CLIENT_IDS: list[str] = Field(default_factory=list)
    ATTENDANCE_IMPORT_SHARED_SECRET: str | None = Field(
        default=None,
        description="外部考勤导入的 HMAC 签名密钥（留空则外部通道关闭）",
    )

    # --- 薪资基准（可配置，勿硬编码）---
    STANDARD_WORKDAYS: float = Field(default=21.75, gt=0, description="月工作日，用于日薪折算")
    MONTHLY_SALARY_DAYS: float = Field(default=21.75, gt=0, description="月计薪天数，仅用于加班费基数")
    DAILY_WORK_HOURS: float = Field(default=8.0, gt=0)
    CURRENCY: str = "CNY"

    @field_validator("COOKIE_SAMESITE")
    @classmethod
    def _validate_samesite(cls, v: str) -> str:
        if v not in ("Lax", "Strict", "None"):
            raise ValueError("COOKIE_SAMESITE 必须是 Lax/Strict/None 之一")
        return v

    @field_validator("SECRET_KEY", "CSRF_SECRET")
    @classmethod
    def _validate_secret(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("密钥长度不足 32 位")
        return v

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.lower() in ("production", "prod")


@lru_cache
def get_settings() -> Settings:
    """惰性读取配置。

    刻意不在模块导入时实例化：否则本地做类型检查/静态分析（不启服务、不带环境变量）
    会直接抛 ValidationError，违反"本地不部署服务"约束下仍要能做静态检查的要求。
    """
    return Settings()


# 供 alembic 使用的同步连接串
def get_sync_database_url() -> str:
    return (
        get_settings()
        .DATABASE_URL.replace("+asyncpg", "")
        .replace("postgresql+async://", "postgresql://")
    )