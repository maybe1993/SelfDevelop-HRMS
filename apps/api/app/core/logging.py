"""结构化日志与敏感字段脱敏。

强制规则（见 docs/design/rbac-and-security-design.md §9）：
日志**禁止**记录口令、完整身份证号、完整银行账号、完整金额明细。
此模块是这条规则的唯一实现点，业务代码一律经由它输出。
"""
from __future__ import annotations

import json
import logging
import sys
from typing import Any

# 需要脱敏的字段名（小写匹配）
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "password", "passwd", "pwd", "secret", "token", "api_key", "apikey",
        "authorization", "cookie", "set-cookie", "csrf_token", "access_token",
        "refresh_token", "private_key", "session_id",
        "id_card", "idcard", "id_number", "identity_card",
        "bank_account", "bank_account_no", "card_no",
        "salary", "net_pay", "gross_pay", "amount", "balance",
    }
)

# 身份证：保留前 1 位与后 1 位，其余掩码
_ID_CARD_RE = __import__("re").compile(r"^\d{6}(?:\d{8})(?:[\dXx]{4})$")


def _mask_value(value: Any) -> Any:
    """对疑似身份证号做部分掩码，保留可辨识性但不可还原。"""
    if isinstance(value, str) and _ID_CARD_RE.match(value.strip()):
        return value[:1] + "*" * 13 + value[-1]
    return value


def redact(payload: dict[str, Any]) -> dict[str, Any]:
    """递归脱敏任意嵌套结构。

    只处理已知敏感键；对未知键保留原值，避免过度脱敏影响排查。
    """
    result: dict[str, Any] = {}
    for key, value in payload.items():
        low = key.lower()
        if low in SENSITIVE_KEYS:
            result[key] = "***"
        elif isinstance(value, dict):
            result[key] = redact(value)
        elif isinstance(value, (list, tuple)):
            result[key] = [_mask_value(v) if not isinstance(v, dict) else redact(v) for v in value]
        else:
            result[key] = _mask_value(value)
    return result


class JsonFormatter(logging.Formatter):
    """输出单行 JSON，便于容器日志采集。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for attr in ("request_id", "user_id", "trace_id", "path", "method", "status_code", "duration_ms"):
            if hasattr(record, attr):
                payload[attr] = getattr(record, attr)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        # 结构化上下文
        extra = getattr(record, "context", None)
        if isinstance(extra, dict):
            payload.update(redact(extra))
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """初始化根日志器；幂等，可重复调用。"""
    root = logging.getLogger()
    if getattr(root, "_hrms_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    root._hrms_configured = True  # type: ignore[attr-defined]


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)