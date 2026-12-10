"""从已关联的去敏回执和 ASGI 缓冲记录校验、汇总 B–C。"""

import argparse
from collections import Counter
import json
from math import ceil, isfinite
from pathlib import Path

from collect import ROUTES, index, read_objects


BUCKETS = ("queue_wait", "checkout_excluding_queue", "cursor_execute_excluding_checkout", "other")
CONTROL_BUCKET = dict(zip(("queue", "checkout", "cursor", "other"), BUCKETS))
COUNT_KEYS = {"checkout", "queue_wait", "cursor_execute"}
TIMING_KEYS = {"bc", "checkout_cursor_overlap", *BUCKETS}
CONTROLS = ("baseline", *CONTROL_BUCKET, "off")


def validate(timing_path, correlated_path, target, expected, control=None, pilot_path=None):
    total = expected + (2 if pilot_path is not None else 0)
    log = list(read_objects([timing_path], mixed_logs=True))
    found = [row for row in log if row.get("kind") == "portal-asgi-timing"]
    wanted = [row for row in log if row.get("kind") == "portal-db-timing-summary"]
    base = [row for row in log if row.get("kind") == "portal-asgi-timing-summary"]
    index_by_id = index(found)
    issues = Counter()
    if len(found) != total or len(index_by_id) != total or len(wanted) != 1 or len(base) != 1:
        issues["flush_or_count"] += 1
    else:
        for summary in (*wanted, *base):
            if (summary["path"] != ROUTES["requests"] or summary["observed"] != total
                    or summary["buffered"] != total or summary["overflow"] != 0):
                issues["flush_or_count"] += 1
        if (wanted[0]["invalid_samples"] != 0 or wanted[0]["control"] != control
                or wanted[0]["control_used"] is not (control is not None)
                or base[0]["control"] != ("B-C" if control == "other" else None)
                or base[0]["control_used"] is not (control == "other")
                or any(base[0]["missing"].values())):
            issues["control_or_probe_integrity"] += 1

    def read_rows(path):
        receipt = json.loads(path.read_bytes())
        if receipt["status"] != "PASS" or not receipt["client_complete"]:
            issues["incomplete_correlation"] += 1
        return [row for row in receipt["requests"] if row["target"] == target and row["route"] == "requests"]

    rows = read_rows(correlated_path)
    pilot = read_rows(pilot_path) if pilot_path else []
    pilot_ids = {row["request_id"] for row in pilot}
    ids = Counter(row["request_id"] for row in rows + pilot)
    if (len(rows) != expected or len(pilot) != total - expected or set(ids) != set(index_by_id)
            or any(value != 1 for value in ids.values())):
        issues["request_ids"] += 1

    matched = []
    for row in rows + pilot:
        matches = index_by_id.get(row["request_id"], [])
        if (len(matches) != 1 or row["status"] != 200 or not row["business_ok"]
                or row["same_as_first_valid_read"] is not True or row["error"] or row["correlation_issues"]):
            issues["request_readback"] += 1
            continue
        timing = matches[0]
        marks = timing["ms_since_a"]
        db = timing.get("db_bc")
        if (not db or db["issues"] or timing["path"] != ROUTES["requests"]
                or set(marks) != set("ABCDEF") or marks["A"] != 0
                or [marks[key] for key in "ABCDEF"] != sorted(marks.values())):
            issues["request_timing_shape"] += 1
            continue
        counts, ms = db["counts"], db["ms"]
        if (set(counts) != COUNT_KEYS or set(ms) != TIMING_KEYS
                or any(type(value) is not int or not 0 <= value <= 256 for value in counts.values())
                or not counts["checkout"] or not counts["cursor_execute"]
                or any(type(value) not in (int, float) or not isfinite(value) or value < 0 for value in ms.values())
                or ms["checkout_cursor_overlap"] != 0
                or abs(ms["bc"] - sum(ms[key] for key in BUCKETS)) >= .004
                or abs(ms["bc"] - (marks["C"] - marks["B"])) >= .003
                or abs(ms["bc"] - row["application"]["app_ms"]) >= .012):
            issues["request_timing_disagreement"] += 1
            continue
        matched.append({"request_id": row["request_id"], "subject": row["subject"],
                        "control_used": db["control_used"], "client_http_ms": row["client_http_ms"],
                        "ms": ms, "counts": counts})
    if any(row["control_used"] not in (None, control) for row in matched):
        issues["unexpected_request_control"] += 1
    if sum(row["control_used"] is not None for row in matched) != int(control is not None):
        issues["request_control_count"] += 1
    return [row for row in matched if row["request_id"] not in pilot_ids], issues


def calibration(root, target):
    pairs = {}
    failures = {}
    for stage in CONTROLS:
        detail, issues = validate(root / stage / "api.jsonl", root / stage / "correlated.json", target, 2,
                                  control=stage if stage in CONTROL_BUCKET else None)
        if issues:
            failures[stage] = issues
        pairs[stage] = detail
    intervals = {}
    if not failures:
        for stage, metric in CONTROL_BUCKET.items():
            controlled = next(row for row in pairs[stage] if row["control_used"] == stage)
            reference = [row["ms"][metric] for phase in ("baseline", "off")
                         for row in pairs[phase] if row["subject"] == controlled["subject"]]
            value = controlled["ms"][metric]
            delta = value - max(reference)
            if value < 47 or delta < 35:
                failures[stage] = {"delay_missing_from_expected_bucket": 1}
            intervals[stage] = {"ms": value, "increase_ms": round(delta, 3)}
    return {"status": "NEEDS_REVIEW" if failures else "PASS", "controls": intervals,
            "issues": failures, "reads": pairs}


def matrix(timing_path, receipt_path, target, expected, pilot_path):
    matched, issues = validate(timing_path, receipt_path, target, expected, pilot_path=pilot_path)
    slow = sorted(matched, key=lambda row: row["client_http_ms"], reverse=True)[:ceil(expected * .05)]

    def percentile(values, fraction):
        return sorted(values)[ceil(len(values) * fraction) - 1] if values else None

    results = {"status": "NEEDS_REVIEW" if issues else "PASS", "issues": issues,
               "matched": len(matched), "tail_count": len(slow), "tail_request_ids": [row["request_id"] for row in slow]}
    for key, values in (("all", matched), ("http_tail", slow)):
        results[key] = {
            metric: {"p50_ms": percentile([row["ms"][metric] for row in values], .50),
                     "p95_ms": percentile([row["ms"][metric] for row in values], .95)}
            for metric in ("bc", *BUCKETS)
        }
        results[key]["counts"] = {metric: sum(row["counts"][metric] for row in values) for metric in COUNT_KEYS}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="mode", required=True)
    positive = subparsers.add_parser("calibration")
    positive.add_argument("directory", type=Path)
    positive.add_argument("--target", choices=("a", "b"), default="b")
    sample = subparsers.add_parser("matrix")
    sample.add_argument("--timing", type=Path, required=True)
    sample.add_argument("--correlated", type=Path, required=True)
    sample.add_argument("--target", choices=("a", "b"), required=True)
    sample.add_argument("--expected", type=int, default=800)
    sample.add_argument("--pilot-correlated", type=Path)
    args = parser.parse_args()
    if args.mode == "calibration":
        result = calibration(args.directory, args.target)
    else:
        result = matrix(args.timing, args.correlated, args.target, args.expected, args.pilot_correlated)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
