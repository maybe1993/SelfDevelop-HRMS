"""外部考勤数据导入核心（幂等 + 字段映射 + 校验）。

对应 docs/design/attendance-and-import-api.md §4。

用户明确要求：考勤数据暂定外部导入，必须预留接口给外部 App 使用。
本模块是**契约的核心**：幂等、映射可配置、错误可定位、重复上报不产生脏数据。

安全：外部系统的鉴权在 API 层完成（HMAC 签名 + 时间戳防重放），
本模块只负责数据正确性。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from datetime import date, datetime, timedelta, timezone

# --- 导入状态 ---
STATUS_SUCCESS = "success"
STATUS_DUPLICATE = "duplicate"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"

# --- 错误码（对外契约，外部系统据此处理）---
ERR_PERSON_NOT_FOUND = "PERSON_NOT_FOUND"
ERR_PERSON_INACTIVE = "PERSON_INACTIVE"
ERR_ENUM_UNKNOWN = "ENUM_UNKNOWN"
ERR_DATE_INVALID = "DATE_INVALID"
ERR_NUMBER_INVALID = "NUMBER_INVALID"
ERR_REQUIRED_FIELD_MISSING = "REQUIRED_FIELD_MISSING"
ERR_FIELD_NOT_MAPPED = "FIELD_NOT_MAPPED"
ERR_DUPLICATE_ROW = "DUPLICATE_ROW"
ERR_CONFLICT_CONTENT = "CONFLICT_CONTENT"
ERR_SHIFT_CONFLICT = "SHIFT_CONFLICT"
ERR_TIMESTAMP_EXPIRED = "TIMESTAMP_EXPIRED"
ERR_SIGNATURE_INVALID = "SIGNATURE_INVALID"

VALID_PUNCH_TYPES = frozenset({"punch_in", "punch_out"})


@dataclass
class ImportError:
    """单行错误，精确到行号与字段，便于外部系统修正后重传。"""

    row_number: int
    external_id: str | None
    field: str | None
    code: str
    message: str
    retryable: bool = False

    def to_dict(self) -> dict:
        return {
            "row_number": self.row_number,
            "external_id": self.external_id,
            "field": self.field,
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }


@dataclass
class ImportResult:
    """导入批次结果。"""

    batch_no: str
    total_rows: int = 0
    success_rows: int = 0
    duplicate_rows: int = 0
    failed_rows: int = 0
    errors: list[ImportError] = field(default_factory=list)
    errors_by_code: dict[str, list[ImportError]] = field(default_factory=dict)

    def add_error(self, err: ImportError) -> None:
        self.errors.append(err)
        self.errors_by_code.setdefault(err.code, []).append(err)

    @property
    def status(self) -> str:
        if self.failed_rows == 0 and self.duplicate_rows == 0:
            return STATUS_SUCCESS
        if self.success_rows == 0 and self.duplicate_rows > 0:
            return STATUS_DUPLICATE
        return STATUS_PARTIAL

    def to_dict(self) -> dict:
        return {
            "batch_no": self.batch_no,
            "status": self.status,
            "total_rows": self.total_rows,
            "success_rows": self.success_rows,
            "duplicate_rows": self.duplicate_rows,
            "failed_rows": self.failed_rows,
            "errors": [e.to_dict() for e in self.errors],
            "error_summary": {
                code: len(errs) for code, errs in self.errors_by_code.items()
            },
        }


# ---------- 签名与防重放 ----------
def build_signature_string(
    *, method: str, path: str, timestamp: str, body: str
) -> str:
    """构造待签名字符串。

    格式固定为 METHOD \\n PATH \\n TIMESTAMP \\n sha256(body)，
    避免歧义注入（例如 path 中含换行）。
    """
    import hashlib

    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return f"{method}\n{path}\n{timestamp}\n{body_hash}"


def verify_signature(
    *,
    method: str,
    path: str,
    timestamp: str,
    body: str,
    provided_signature: str | None,
    secret: str,
    now: datetime | None = None,
    tolerance_seconds: int = 300,
) -> tuple[bool, str]:
    """校验 HMAC 签名与时间戳。

    Returns:
        (是否通过, 错误码)
        错误码为空表示通过。
    """
    import hmac
    from hashlib import sha256

    if not provided_signature:
        return False, ERR_SIGNATURE_INVALID

    # 时间戳防重放
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False, ERR_TIMESTAMP_EXPIRED

    now = now or datetime.now(timezone.utc)
    if abs((now - datetime.fromtimestamp(ts, tz=timezone.utc)).total_seconds()) > tolerance_seconds:
        return False, ERR_TIMESTAMP_EXPIRED

    payload = build_signature_string(method=method, path=path, timestamp=timestamp, body=body)
    expected = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), sha256).hexdigest()
    # 常量时间比较，避免时序侧信道
    if not hmac.compare_digest(expected, provided_signature):
        return False, ERR_SIGNATURE_INVALID
    return True, ""


# ---------- 字段映射 ----------
@dataclass(frozen=True)
class FieldMapping:
    """外部字段 → 系统字段的映射配置（可版本化，不硬编码）。"""

    version: str
    # 系统字段 -> 外部来源列名
    mapping: dict[str, str]
    required_fields: tuple[str, ...] = ()

    def resolve(self, record: dict, system_field: str) -> object:
        source = self.mapping.get(system_field)
        if source is None:
            return None
        return record.get(source)


def missing_required(mapping: FieldMapping, record: dict) -> list[str]:
    """检查必填字段是否已映射且有值。"""
    missing: list[str] = []
    for field in mapping.required_fields:
        source = mapping.mapping.get(field)
        if source is None:
            missing.append(field)
        elif record.get(source) in (None, ""):
            missing.append(field)
    return missing


def unmapped_extra_fields(mapping: FieldMapping, record: dict) -> list[str]:
    """返回记录中未被映射的来源列（忽略而非报错，但可追溯）。"""
    used = set(mapping.mapping.values())
    return [k for k in record.keys() if k not in used]


# ---------- 值解析 ----------
def parse_date(value: object, field: str, row: int, result: ImportResult) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    result.add_error(
        ImportError(row, None, field, ERR_DATE_INVALID, f"日期「{text}」格式无法解析")
    )
    return None


def parse_time_minute(value: object, field: str, row: int, result: ImportResult) -> int | None:
    """解析 "08:30" / "08:30:00" / 510 → 分钟数。允许跨日（>1440）。"""
    if value in (None, ""):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.hour * 60 + parsed.minute
        except ValueError:
            continue
    result.add_error(
        ImportError(row, None, field, ERR_DATE_INVALID, f"时间「{text}」格式无法解析")
    )
    return None


def parse_decimal(
    value: object, field: str, row: int, result: ImportResult
) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        result.add_error(
            ImportError(row, None, field, ERR_NUMBER_INVALID, f"数值「{value}」无法解析")
        )
        return None


# ---------- 幂等 ----------
def _sanitize(part: str) -> str:
    """净化批次号片段：只保留字母数字与 - _ .，其余替换为 _。

    不能简单截断——截断会把区分不同来源系统的信息丢掉，
    导致 partner-a/B1 与 partner-b/B1 生成相同批次号（服务器实测）。
    """
    cleaned = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in part.strip())
    return cleaned or "X"


def build_batch_no(source_system: str, client_batch_no: str, work_date: date | None = None) -> str:
    """生成系统侧批次号，便于对账与追溯。

    必须完整保留 source_system：不同外部系统的同名批次不能相互碰撞，
    否则 A 系统的重试会命中 B 系统的批次记录。
    """
    parts = [_sanitize(source_system).upper(), _sanitize(client_batch_no)]
    if work_date:
        parts.append(work_date.strftime("%Y%m%d"))
    joined = "-".join(parts)
    # 只在超长时截断整体，且保留前段来源信息
    return joined[:120]


def classify_existing(
    *, external_id: str, existing_hash: str | None, incoming_hash: str
) -> tuple[bool, str | None]:
    """判定重复行。

    Returns:
        (是否跳过, 错误码)
        - 完全相同 → 跳过，code=None（**不报错**，否则上游会无休止重试）
        - 相同 external_id 但内容不同 → 拒绝，code=CONFLICT_CONTENT
        - 不存在 → 不跳过
    """
    if existing_hash is None:
        return False, None
    if existing_hash == incoming_hash:
        return True, None
    return True, ERR_CONFLICT_CONTENT


def content_hash(payload: dict, keys: tuple[str, ...]) -> str:
    """内容指纹，用于区分「完全重复」与「同键不同内容」。"""
    import hashlib

    canonical = "|".join(str(payload.get(k, "")) for k in sorted(keys))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


# ---------- 预校验报告 ----------
def build_precheck_report(
    records: list[dict],
    mapping: FieldMapping,
    known_employee_nos: set[str],
) -> ImportResult:
    """导入前的预校验：只报告问题，不写库。

    对应前端导入向导的「预校验报告」步骤——
    HR 要在真正导入前就看到会失败多少行。
    """
    result = ImportResult(batch_no="precheck")
    result.total_rows = len(records)

    for idx, record in enumerate(records, start=1):
        external_id = record.get(mapping.mapping.get("external_id", "external_id"))

        missing = missing_required(mapping, record)
        for field in missing:
            code = ERR_FIELD_NOT_MAPPED if field not in mapping.mapping else ERR_REQUIRED_FIELD_MISSING
            result.add_error(
                ImportError(idx, external_id, field, code, f"必填字段「{field}」缺失")
            )
        if missing:
            continue

        emp_no = str(record.get(mapping.mapping.get("employee_no", ""), "")).strip()
        if not emp_no:
            result.add_error(ImportError(idx, external_id, "employee_no", ERR_REQUIRED_FIELD_MISSING, "请填写员工工号"))
        elif emp_no not in known_employee_nos:
            result.add_error(
                ImportError(
                    idx, external_id, "employee_no",
                    ERR_PERSON_NOT_FOUND, f"工号「{emp_no}」在系统中不存在",
                )
            )

        work_date = parse_date(
            mapping.resolve(record, "work_date"), "work_date", idx, result
        )
        if work_date is None:
            result.add_error(
                ImportError(idx, external_id, "work_date", ERR_REQUIRED_FIELD_MISSING, "缺少考勤日期")
            )

        punch_type = mapping.resolve(record, "punch_type")
        if punch_type and str(punch_type) not in VALID_PUNCH_TYPES:
            result.add_error(
                ImportError(
                    idx, external_id, "punch_type", ERR_ENUM_UNKNOWN,
                    f"打卡类型「{punch_type}」无效，可选：{sorted(VALID_PUNCH_TYPES)}",
                )
            )

        parse_time_minute(
            mapping.resolve(record, "punch_minute"), "punch_minute", idx, result
        )

    result.failed_rows = len({err.row_number for err in result.errors})
    return result


def reconciliation_report(
    *, work_date: date, local_rows: int, external_rows: int, matched_rows: int
) -> dict:
    """对账：以**外部系统为准**，差异转人工审核，不自动覆盖。

    自动覆盖会毁掉 HR 手工修正过的数据（INV-015）。
    """
    missing_in_local = max(0, external_rows - matched_rows)
    missing_in_external = max(0, local_rows - matched_rows)
    return {
        "work_date": work_date.isoformat(),
        "local_rows": local_rows,
        "external_rows": external_rows,
        "matched_rows": matched_rows,
        "missing_in_local": missing_in_local,
        "missing_in_external": missing_in_external,
        "has_difference": (missing_in_local or missing_in_external) > 0,
        "resolution": "manual_review",
        "note": "以外部系统为准，差异需人工确认后处理，系统不会自动覆盖人工修正",
    }
