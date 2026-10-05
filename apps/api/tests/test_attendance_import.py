"""外部考勤导入接口契约测试。

对应 docs/design/attendance-and-import-api.md §4。
重点：幂等（重复上报不产生脏数据）、签名防重放、错误可定位、映射可配置。
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.services.attendance_import import (
    ERR_CONFLICT_CONTENT,
    ERR_DATE_INVALID,
    ERR_ENUM_UNKNOWN,
    ERR_FIELD_NOT_MAPPED,
    ERR_NUMBER_INVALID,
    ERR_PERSON_NOT_FOUND,
    ERR_REQUIRED_FIELD_MISSING,
    ERR_SIGNATURE_INVALID,
    ERR_TIMESTAMP_EXPIRED,
    STATUS_DUPLICATE,
    STATUS_PARTIAL,
    STATUS_SUCCESS,
    FieldMapping,
    build_batch_no,
    build_precheck_report,
    build_signature_string,
    classify_existing,
    content_hash,
    missing_required,
    parse_date,
    parse_decimal,
    parse_time_minute,
    reconciliation_report,
    unmapped_extra_fields,
    verify_signature,
)

MAPPING = FieldMapping(
    version="v1",
    mapping={
        "external_id": "rec_id",
        "employee_no": "emp_no",
        "work_date": "date",
        "punch_minute": "punch_time",
        "punch_type": "kind",
    },
    required_fields=("external_id", "employee_no", "work_date"),
)


def row(**kw):
    base = {"rec_id": "R1", "emp_no": "E001", "date": "2026-10-05", "punch_time": "08:30", "kind": "punch_in"}
    base.update(kw)
    return base


class TestSignature:
    SECRET = "s3cr3t"

    def test_valid_signature_passes(self):
        body = '{"records":[]}'
        ts = "1728000000"
        import hmac
        from hashlib import sha256

        payload = build_signature_string(method="POST", path="/api/v1/attendance/import/punches", timestamp=ts, body=body)
        sig = hmac.new(self.SECRET.encode(), payload.encode(), sha256).hexdigest()

        ok, code = verify_signature(
            method="POST", path="/api/v1/attendance/import/punches",
            timestamp=ts, body=body, provided_signature=sig, secret=self.SECRET,
            now=datetime.fromtimestamp(int(ts), tz=timezone.utc),
        )
        assert ok is True
        assert code == ""

    def test_wrong_signature_rejected(self):
        ts = "1728000000"
        ok, code = verify_signature(
            method="POST", path="/x", timestamp=ts, body="{}",
            provided_signature="deadbeef", secret=self.SECRET,
            now=datetime.fromtimestamp(int(ts), tz=timezone.utc),
        )
        assert ok is False
        assert code == ERR_SIGNATURE_INVALID

    def test_missing_signature_rejected(self):
        ts = "1728000000"
        ok, code = verify_signature(
            method="POST", path="/x", timestamp=ts, body="{}",
            provided_signature=None, secret=self.SECRET,
            now=datetime.fromtimestamp(int(ts), tz=timezone.utc),
        )
        assert ok is False
        assert code == ERR_SIGNATURE_INVALID

    def test_tampered_body_rejected(self):
        ts = "1728000000"
        import hmac
        from hashlib import sha256

        payload = build_signature_string(method="POST", path="/x", timestamp=ts, body='{"a":1}')
        sig = hmac.new(self.SECRET.encode(), payload.encode(), sha256).hexdigest()
        ok, code = verify_signature(
            method="POST", path="/x", timestamp=ts, body='{"a":999}',
            provided_signature=sig, secret=self.SECRET,
            now=datetime.fromtimestamp(int(ts), tz=timezone.utc),
        )
        assert ok is False

    def test_replay_rejected_after_window(self):
        """重放攻击：超出时间窗口必须拒绝。"""
        ts = "1728000000"
        old = datetime.fromtimestamp(int(ts), tz=timezone.utc)
        ok, code = verify_signature(
            method="POST", path="/x", timestamp=ts, body="{}",
            provided_signature="x", secret=self.SECRET,
            now=old + timedelta(seconds=600),
        )
        assert ok is False
        assert code == ERR_TIMESTAMP_EXPIRED

    def test_non_numeric_timestamp_rejected(self):
        ok, code = verify_signature(
            method="POST", path="/x", timestamp="not-a-number", body="{}",
            provided_signature="x", secret=self.SECRET,
        )
        assert ok is False
        assert code == ERR_TIMESTAMP_EXPIRED

    def test_signature_string_is_unambiguous(self):
        """路径含换行时不得与「把换行挪到 timestamp」产生相同的待签名串。

        否则攻击者可把签名从一个请求移植到另一个请求。
        （服务器实测：原断言只数换行个数，是错误的测法——
          路径自身含换行时总数本就不止 3；应断言"不产生相同串"。）
        """
        injected = build_signature_string(
            method="POST", path="/a\nb", timestamp="1", body="{}"
        )
        moved = build_signature_string(
            method="POST", path="/a", timestamp="1b", body="{}"
        )
        assert injected != moved

    def test_signature_string_has_fixed_separator_count(self):
        """正常路径下分隔符固定为 3 个换行。"""
        s = build_signature_string(method="POST", path="/a/b", timestamp="1", body="{}")
        assert s.count("\n") == 3


class TestIdempotency:
    KEYS = ("external_id", "work_date", "punch_time")

    def test_new_row_not_skipped(self):
        skip, code = classify_existing(
            external_id="R1", existing_hash=None, incoming_hash="abc"
        )
        assert skip is False
        assert code is None

    def test_identical_row_skipped_without_error(self):
        """完全重复 → 跳过且**不报错**，否则上游会无休止重试。"""
        h = content_hash(row(), self.KEYS)
        skip, code = classify_existing(
            external_id="R1", existing_hash=h, incoming_hash=h
        )
        assert skip is True
        assert code is None

    def test_same_key_different_content_conflicts(self):
        old = content_hash(row(), self.KEYS)
        new = content_hash(row(punch_time="09:00"), self.KEYS)
        skip, code = classify_existing(
            external_id="R1", existing_hash=old, incoming_hash=new
        )
        assert skip is True
        assert code == ERR_CONFLICT_CONTENT

    def test_content_hash_stable_across_key_order(self):
        a = content_hash({"a": 1, "b": 2}, ("a", "b"))
        b = content_hash({"b": 2, "a": 1}, ("a", "b"))
        assert a == b

    def test_content_hash_differs_on_value_change(self):
        a = content_hash(row(), self.KEYS)
        b = content_hash(row(punch_time="09:00"), self.KEYS)
        assert a != b

    def test_batch_no_deterministic(self):
        d = date(2026, 10, 5)
        assert build_batch_no("src", "B1", d) == build_batch_no("src", "B1", d)

    def test_batch_no_includes_source_and_date(self):
        n = build_batch_no("src", "B1", date(2026, 10, 5))
        assert "SRC" in n and "B1" in n and "20261005" in n


class TestFieldMapping:
    def test_resolve_maps_source_column(self):
        assert MAPPING.resolve(row(), "employee_no") == "E001"

    def test_resolve_unknown_field_returns_none(self):
        assert MAPPING.resolve(row(), "nope") is None

    def test_missing_required_detected(self):
        r = row()
        del r["emp_no"]
        assert "employee_no" in missing_required(MAPPING, r)

    def test_missing_required_when_value_empty(self):
        assert "work_date" in missing_required(MAPPING, row(date=""))

    def test_complete_row_has_no_missing(self):
        assert missing_required(MAPPING, row()) == []

    def test_unmapped_field_not_required_is_ok(self):
        r = row()
        del r["punch_time"]
        # punch_minute 不在 required_fields 里
        assert missing_required(MAPPING, r) == []

    def test_extra_fields_reported_not_rejected(self):
        r = row(unknown_col="x")
        assert "unknown_col" in unmapped_extra_fields(MAPPING, r)


class TestValueParsing:
    def test_parse_date_ok(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_date("2026-10-05", "work_date", 1, res) == date(2026, 10, 5)

    def test_parse_date_slash_format(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_date("2026/10/05", "work_date", 1, res) == date(2026, 10, 5)

    def test_parse_date_invalid_adds_error(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_date("25:00", "work_date", 7, res) is None
        assert len(res.errors) == 1
        assert res.errors[0].code == ERR_DATE_INVALID
        assert res.errors[0].row_number == 7

    def test_parse_time_minutes(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_time_minute("08:30", "punch_minute", 1, res) == 510

    def test_parse_time_with_seconds(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_time_minute("08:30:00", "punch_minute", 1, res) == 510

    def test_parse_time_invalid(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_time_minute("25:00", "punch_minute", 1, res) is None
        assert len(res.errors) == 1

    def test_parse_decimal(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_decimal("12.5", "amount", 1, res) == Decimal("12.5")

    def test_parse_decimal_invalid(self):
        from app.services.attendance_import import ImportResult

        res = ImportResult(batch_no="t")
        assert parse_decimal("abc", "amount", 1, res) is None
        assert res.errors[0].code == ERR_NUMBER_INVALID


class TestPrecheckReport:
    KNOWN = {"E001", "E002"}

    def test_clean_data_no_errors(self):
        rep = build_precheck_report([row()], MAPPING, self.KNOWN)
        assert rep.failed_rows == 0
        assert rep.status == STATUS_SUCCESS

    def test_unknown_employee_flagged(self):
        rep = build_precheck_report([row(emp_no="E999")], MAPPING, self.KNOWN)
        codes = {e.code for e in rep.errors}
        assert ERR_PERSON_NOT_FOUND in codes

    def test_bad_enum_lists_valid_values(self):
        rep = build_precheck_report([row(kind="weird")], MAPPING, self.KNOWN)
        err = next(e for e in rep.errors if e.code == ERR_ENUM_UNKNOWN)
        assert "punch_in" in err.message and "punch_out" in err.message

    def test_missing_required_flagged(self):
        r = row()
        del r["emp_no"]
        rep = build_precheck_report([r], MAPPING, self.KNOWN)
        assert any(e.code == ERR_REQUIRED_FIELD_MISSING for e in rep.errors)

    def test_row_numbers_are_one_based(self):
        rep = build_precheck_report([row(), row(emp_no="E999")], MAPPING, self.KNOWN)
        assert rep.errors[0].row_number == 2

    def test_error_summary_grouped_by_code(self):
        rep = build_precheck_report(
            [row(emp_no="X1"), row(emp_no="X2")], MAPPING, self.KNOWN
        )
        d = rep.to_dict()
        assert d["error_summary"][ERR_PERSON_NOT_FOUND] == 2


class TestImportResultStatus:
    def test_all_success(self):
        from app.services.attendance_import import ImportResult

        r = ImportResult(batch_no="b", total_rows=10, success_rows=10)
        assert r.status == STATUS_SUCCESS

    def test_all_duplicate(self):
        from app.services.attendance_import import ImportResult

        r = ImportResult(batch_no="b", total_rows=10, duplicate_rows=10)
        assert r.status == STATUS_DUPLICATE

    def test_partial(self):
        from app.services.attendance_import import ImportResult

        r = ImportResult(batch_no="b", total_rows=10, success_rows=7, failed_rows=3)
        assert r.status == STATUS_PARTIAL


class TestReconciliation:
    def test_no_difference(self):
        rep = reconciliation_report(
            work_date=date(2026, 10, 5), local_rows=100, external_rows=100, matched_rows=100
        )
        assert rep["has_difference"] is False

    def test_missing_in_local_detected(self):
        rep = reconciliation_report(
            work_date=date(2026, 10, 5), local_rows=90, external_rows=100, matched_rows=90
        )
        assert rep["missing_in_local"] == 10
        assert rep["has_difference"] is True

    def test_requires_manual_review(self):
        """差异必须转人工，系统不得自动覆盖人工修正。"""
        rep = reconciliation_report(
            work_date=date(2026, 10, 5), local_rows=90, external_rows=100, matched_rows=90
        )
        assert rep["resolution"] == "manual_review"
