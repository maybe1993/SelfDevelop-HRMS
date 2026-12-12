"""按入口原生日志关联本人申请读取，保留未测完整的原因。"""
from collections import Counter, defaultdict
import json
from math import ceil, isfinite
from pathlib import Path
import re


ROUTE = "/api/v1/my/requests/page"
REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
LIMIT_MS = 500


def records(path, *, mixed=False):
    with Path(path).open() as stream:
        for line in stream:
            if not line.strip() or (mixed and not line.startswith("{")):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                if mixed:
                    continue
                raise
            if isinstance(row, dict):
                yield row


def by_id(rows):
    result = defaultdict(list)
    for row in rows:
        key = row.get("request_id")
        if isinstance(key, str) and REQUEST_ID.fullmatch(key):
            result[key].append(row)
    return result


def number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) and result >= 0 else None


def p95(values):
    return sorted(values)[ceil(0.95 * len(values)) - 1]


def summarize(directory, *, subjects, concurrency, rounds, drive_exit):
    objects = list(records(directory / "client.jsonl"))
    plan = {"kind": "plan", "order": ["b"] * rounds, "routes": ["requests"],
            "subjects": subjects, "concurrency": concurrency}
    reads = [row for row in objects if row.get("kind") == "read"]
    expected = Counter(
        ("b", round_number, "requests", person, (person - 1) // concurrency + 1)
        for round_number in range(1, rounds + 1)
        for person in range(1, subjects + 1)
    )
    observed = Counter((row["target"], row["round"], row["route"], row["subject"], row["batch"]) for row in reads)
    issues = Counter()
    if drive_exit:
        issues["DRIVER_NONZERO"] += 1
    if [row for row in objects if row.get("kind") != "read"] != [plan] or observed != expected:
        issues["PLAN_OR_COUNT"] += 1

    edge_index = by_id(row for row in records(directory / "nginx.private.log", mixed=True)
                       if row.get("route") == "api" and "duration_seconds" in row)
    api_index = by_id(row for row in records(directory / "api.private.log", mixed=True)
                      if row.get("logger") == "hrms.api" and row.get("path") == ROUTE and row.get("method") == "GET")
    seen = Counter(row["request_id"] for row in reads)
    joined = []
    for row in reads:
        key = row["request_id"]
        row_issues = []
        if (row["status"] != 200 or row["error"] is not None or row["business_ok"] is not True
                or row["same_as_first_valid_read"] is not True):
            row_issues.append("HTTP_OR_BUSINESS_READBACK")
        if not isinstance(key, str) or not REQUEST_ID.fullmatch(key) or seen[key] != 1:
            row_issues.append("MISSING_OR_DUPLICATE_CLIENT_ID")
        edge, api = edge_index.get(key, []), api_index.get(key, [])
        if len(edge) != 1 or edge[0].get("status") != "200" or number(edge[0].get("duration_seconds")) is None:
            row_issues.append("EDGE_LOG_MISSING_DUPLICATE_OR_INVALID")
        if len(api) != 1 or api[0].get("status_code") != 200 or number(api[0].get("duration_ms")) is None:
            row_issues.append("API_LOG_MISSING_DUPLICATE_OR_INVALID")
        if number(row.get("client_http_ms")) is None or number(row.get("client_send_delay_ms")) is None:
            row_issues.append("INVALID_CLIENT_TIMING")
        issues.update(row_issues)
        joined.append({**row, "issues": row_issues,
                       "nginx_request_seconds": edge[0].get("duration_seconds") if len(edge) == 1 else None,
                       "app_ms": api[0].get("duration_ms") if len(api) == 1 else None})
    if set(api_index) != set(seen):
        issues["UNMATCHED_API_REQUEST_IDS"] += 1

    result = {"status": "NEEDS_REVIEW" if issues else "PASS", "expected": rounds * subjects,
              "observed": len(reads), "issues": dict(issues), "requests": joined}
    if not issues and rounds > 1:
        values = [row["client_http_ms"] for row in reads]
        by_round = {wave: p95([row["client_http_ms"] for row in reads if row["round"] == wave])
                    for wave in range(1, rounds + 1)}
        http = p95(values)
        result["performance"] = {
            "status": "PASS" if http < LIMIT_MS else "OVER_LIMIT",
            "exclusive_limit_ms": LIMIT_MS, "http_p95_ms": http, "wave_http_p95_ms": by_round,
            "client_send_delay_p95_ms": p95([row["client_send_delay_ms"] for row in reads]),
        }
    return result
