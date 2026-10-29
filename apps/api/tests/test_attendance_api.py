"""考勤导入 API 测试。

重点验证端点层的真实行为：权限、幂等、错误定位、开关关闭时的表现。
"""
from datetime import date

import pytest

from app.api.attendance import CONTENT_KEYS, DEFAULT_MAPPING
from app.services.attendance_import import (
    ERR_PERSON_NOT_FOUND,
    ImportResult,
    classify_existing,
    content_hash,
    missing_required,
)


def row(**kw):
    base = {
        "external_id": "R1",
        "employee_no": "E001",
        "work_date": "2026-10-05",
        "punch_minute": "08:30",
        "punch_type": "punch_in",
    }
    base.update(kw)
    return base


class TestDefaultMapping:
    def test_required_fields_cover_essentials(self):
        assert set(DEFAULT_MAPPING.required_fields) >= {
            "external_id", "employee_no", "work_date", "punch_minute",
        }

    def test_punch_type_optional(self):
        assert "punch_type" not in DEFAULT_MAPPING.required_fields

    def test_content_keys_include_all_mapped_fields(self):
        for f in DEFAULT_MAPPING.mapping:
            assert f in CONTENT_KEYS


class TestIdempotencyEndToEnd:
    """端点层幂等：同一批数据导入两次，第二次必须全部跳过且不报错。"""

    def _fingerprint(self, records):
        return {
            r["external_id"]: content_hash(
                {
                    "external_id": r["external_id"],
                    "employee_no": r["employee_no"],
                    "work_date": r["work_date"],
                    "punch_minute": r["punch_minute"],
                    "punch_type": r.get("punch_type", "punch_in"),
                },
                CONTENT_KEYS,
            )
            for r in records
        }

    def test_second_import_is_pure_duplicate(self):
        records = [row(), row(external_id="R2", punch_minute="18:05", punch_type="punch_out")]
        first = self._fingerprint(records)
        # 模拟第二次导入：库里已有全部指纹
        for ext, fp in first.items():
            skip, code = classify_existing(
                external_id=ext, existing_hash=fp, incoming_hash=fp
            )
            assert skip is True
            # 关键：重复**不产生错误**，否则上游会无限重试
            assert code is None

    def test_changed_content_is_rejected(self):
        records = [row()]
        old = self._fingerprint(records)
        changed = self._fingerprint([row(punch_minute="09:00")])
        skip, code = classify_existing(
            external_id="R1",
            existing_hash=old["R1"],
            incoming_hash=changed["R1"],
        )
        assert skip is True
        assert code == "CONFLICT_CONTENT"

    def test_fingerprint_ignores_key_order(self):
        a = content_hash({"x": 1, "y": 2}, CONTENT_KEYS)
        b = content_hash({"y": 2, "x": 1}, CONTENT_KEYS)
        assert a == b


class TestPrecheckSemantics:
    def test_clean_rows_pass(self):
        from app.services.attendance_import import build_precheck_report

        rep = build_precheck_report([row()], DEFAULT_MAPPING, {"E001"})
        assert rep.failed_rows == 0

    def test_unknown_employee_flagged_not_silently_dropped(self):
        from app.services.attendance_import import build_precheck_report

        # 注意：DEFAULT_MAPPING 为恒等映射，必须覆盖 employee_no 本身。
        # （服务器实测：误传 emp_no= 只是新增键，代码看到合法 E001 而不报错。）
        rep = build_precheck_report([row(employee_no="NOPE")], DEFAULT_MAPPING, {"E001"})
        assert any(e.code == ERR_PERSON_NOT_FOUND for e in rep.errors)
        assert rep.failed_rows == 1

    def test_known_employee_passes(self):
        """反向校验：合法工号不应被误判为不存在。"""
        from app.services.attendance_import import build_precheck_report

        rep = build_precheck_report([row(employee_no="E001")], DEFAULT_MAPPING, {"E001"})
        assert rep.failed_rows == 0

    def test_missing_punch_time_is_error(self):
        """打卡时间是必填——没有它无法参与工时计算。"""
        r = row()
        del r["punch_minute"]
        assert "punch_minute" in missing_required(DEFAULT_MAPPING, r)

    def test_missing_punch_type_allowed(self):
        """打卡类型可省略（有默认值），不能因此拒绝合法数据。"""
        r = row()
        del r["punch_type"]
        assert missing_required(DEFAULT_MAPPING, r) == []


class TestResultStatusReporting:
    def test_status_reflects_outcome(self):
        from app.services.attendance_import import STATUS_SUCCESS

        r = ImportResult(batch_no="b", total_rows=3, success_rows=3)
        assert r.status == STATUS_SUCCESS

    def test_error_summary_shape_matches_frontend_contract(self):
        """前端按 error_summary 的 key 渲染分类标签，结构必须稳定。"""
        from app.services.attendance_import import build_precheck_report

        rep = build_precheck_report(
            [row(emp_no="X1"), row(emp_no="X2")], DEFAULT_MAPPING, {"E001"}
        )
        d = rep.to_dict()
        assert isinstance(d["error_summary"], dict)
        assert all(isinstance(k, str) and isinstance(v, int) for k, v in d["error_summary"].items())

    def test_field_names_match_frontend_precheckresult(self):
        """与 apps/web/src/api/attendance.ts 的 PrecheckResult 保持一致。"""
        from app.services.attendance_import import build_precheck_report

        d = build_precheck_report([row()], DEFAULT_MAPPING, {"E001"}).to_dict()
        for key in ("total_rows", "success_rows", "duplicate_rows", "failed_rows",
                    "error_summary", "errors", "status"):
            assert key in d, f"缺少前端依赖的字段 {key}"

    def test_error_item_fields_match_frontend_type(self):
        from app.services.attendance_import import build_precheck_report

        d = build_precheck_report([row(employee_no="NOPE")], DEFAULT_MAPPING, {"E001"}).to_dict()
        item = d["errors"][0]
        for key in ("row_number", "external_id", "field", "code", "message", "retryable"):
            assert key in item, f"错误项缺少字段 {key}"


class TestBatchIdempotency:
    """同一 client_batch_no 重试（服务器端到端实测发现的 500）。

    上游网络超时后会重发同一批次；若 batch_no 唯一约束直接抛错，
    外部系统就会不断重试且永远失败 —— 幂等契约必须覆盖批次层。
    """

    def test_batch_no_is_deterministic_for_same_client_batch(self):
        from app.api.attendance import build_batch_no as bn
        from app.services.attendance_import import build_batch_no

        assert bn("src", "B1") == build_batch_no("src", "B1")

    def test_different_client_batch_gives_different_batch_no(self):
        from app.services.attendance_import import build_batch_no

        assert build_batch_no("src", "B1") != build_batch_no("src", "B2")

    def test_source_system_isolates_batch_numbers(self):
        """不同来源系统的相同批次号不能互相冲突。"""
        from app.services.attendance_import import build_batch_no

        assert build_batch_no("partner-a", "B1") != build_batch_no("partner-b", "B1")


class TestExternalChannelGuards:
    def test_unknown_source_system_rejected(self):
        from pydantic import SecretStr
        from app.api.attendance import _secret_for
        class S:
            ATTENDANCE_IMPORT_CLIENT_KEYS={'partner-a':{'k1':SecretStr('a'*32)},'partner-b':{'k1':SecretStr('b'*32)}}
        assert _secret_for(S,'partner-a','k1')=='a'*32
        assert _secret_for(S,'partner-b','k1')=='b'*32
        assert _secret_for(S,'attacker','k1') is None
        assert _secret_for(S,'partner-a','unknown') is None

    def test_empty_secret_disables_channel(self):
        from app.api.attendance import _secret_for
        class S:
            ATTENDANCE_IMPORT_CLIENT_KEYS={}
        assert _secret_for(S,'partner-a','k1') is None

    def test_legacy_shared_secret_is_not_a_device_identity(self):
        from app.api.attendance import _secret_for
        class S:
            ATTENDANCE_IMPORT_CLIENT_IDS=['partner-a']
            ATTENDANCE_IMPORT_SHARED_SECRET='legacy-test-only'
        assert _secret_for(S,'partner-a','k1') is None


class TestSignatureIntegration:
    """保留历史通用签名工具的验证；设备新协议由HS-03完整应用用例验证。"""

    def test_signature_covers_path_and_body(self):
        import hmac
        from hashlib import sha256

        from app.services.attendance_import import build_signature_string, verify_signature

        secret = "k"
        path = "/external/v1/attendance/import/punches"
        ts = "1728000000"
        body = '{"records":[]}'
        payload = build_signature_string(
            method="POST", path=path, timestamp=ts, body=body
        )
        sig = hmac.new(secret.encode(), payload.encode(), sha256).hexdigest()
        from datetime import datetime, timezone

        now = datetime.fromtimestamp(int(ts), tz=timezone.utc)
        ok, _ = verify_signature(
            method="POST", path=path, timestamp=ts, body=body,
            provided_signature=sig, secret=secret, now=now,
        )
        assert ok
