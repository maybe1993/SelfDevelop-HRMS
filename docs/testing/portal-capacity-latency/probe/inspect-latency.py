"""从已去敏、已关联的旧回执计算同一请求分段差值。读取文件，不发送请求。"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path


def number(value):
    return type(value) in (int, float) and isfinite(value)


def percentiles(values):
    ordered = sorted(value for value in values if number(value))
    count = len(ordered)
    return {
        "n": count,
        "p50_ms": round(ordered[ceil(count * .50) - 1], 3) if count else None,
        "p95_ms": round(ordered[ceil(count * .95) - 1], 3) if count else None,
    }


def difference(first, *rest):
    return first - sum(rest) if all(number(value) for value in (first, *rest)) else None


def metrics(row):
    edge = row["nginx"] or {}
    api = row["application"] or {}
    elapsed = row.get("client_http_ms")
    client_headers = row.get("client_headers_ms")
    client_release = row.get("client_send_delay_ms")
    edge_total = edge.get("nginx_request_ms")
    upstream_headers = edge.get("upstream_headers_ms")
    upstream_connect = edge.get("upstream_connect_ms")
    application = api.get("app_ms")
    return {
        "client_http": elapsed,
        "client_preconnect": row.get("client_connect_ms"),
        "client_release_to_start": client_release,
        "client_headers_to_body_complete": difference(elapsed, client_headers),
        "client_http_minus_edge_total": difference(elapsed, edge_total),
        "edge_total": edge_total,
        "edge_total_minus_upstream_headers": difference(edge_total, upstream_headers),
        "upstream_connect": upstream_connect,
        "upstream_headers": upstream_headers,
        "upstream_headers_minus_connect_and_app": difference(upstream_headers, upstream_connect, application),
        "app": application,
    }


def summarize(rows, *, tail_only=False):
    samples = sorted(rows, key=lambda row: row["client_http_ms"], reverse=True)
    if tail_only:
        samples = samples[:ceil(len(samples) * .05)]
    fields = defaultdict(list)
    for row in samples:
        for name, value in metrics(row).items():
            fields[name].append(value)
    return {"count": len(samples), **{name: percentiles(values) for name, values in fields.items()}}


def selected_issue(row, concurrency):
    edge = row["nginx"] or {}
    upstream = edge.get("upstream_raw", {})
    return {
        "concurrency": concurrency,
        "version": row["target"], "round": row["round"], "route": row["route"],
        "request_id": row["request_id"], "http_status": row["status"],
        "application_status": (row["application"] or {}).get("status"),
        "issues": row["correlation_issues"],
        "nginx_upstream_status_count": len(str(upstream.get("upstream_status") or "").split(", ")),
        "nginx_upstream_status_values": [
            int(code) for code in str(upstream.get("upstream_status") or "").replace(":", ",").split(",")
            if code.strip().isdigit()
        ],
        "missing_scalar_ms": [name for name in ("upstream_connect_ms", "upstream_headers_ms", "upstream_response_ms")
                              if edge.get(name) is None],
    }


def build(run):
    stages = [("pilot", 1, run / "pilot/c1/correlated.json")]
    stages.extend(("matrix", level, run / "matrix" / f"c{level}" / "correlated.json")
                  for level in (1, 20, 50, 100, 200))
    locations = []
    exceptions = []
    for stage, concurrency, path in stages:
        file_bytes = path.read_bytes()
        contents = json.loads(file_bytes)
        sets = defaultdict(list)
        for row in contents["requests"]:
            assert row["target"] in ("a", "b") and row["route"] in ("requests", "attendance")
            sets[row["target"], row["route"]].append(row)
            if row["correlation_issues"]:
                exceptions.append(selected_issue(row, concurrency))
        for (version, route), rows in sorted(sets.items()):
            complete = [row for row in rows if row["status"] == 200 and row["error"] is None
                        and not row["correlation_issues"] and number(row["client_http_ms"])]
            locations.append({
                "stage": stage, "concurrency": concurrency, "version": version, "route": route,
                "http_counts": dict(Counter(str(row["status"]) for row in rows)),
                "source_sha256": sha256(file_bytes).hexdigest(),
                "matched": summarize(complete),
                "matched_slowest_5_percent": summarize(complete, tail_only=True),
            })
    return {"segments_ms": locations, "correlation_exceptions": exceptions}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.run), ensure_ascii=False, indent=2))
