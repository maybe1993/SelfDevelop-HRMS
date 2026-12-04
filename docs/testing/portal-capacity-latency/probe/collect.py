"""准备隔离 Nginx 配置，并按请求编号合并客户端和两层服务器日志。"""

import argparse
from collections import Counter, defaultdict
import json
from math import ceil, isfinite
from pathlib import Path
import re


ROUTES = {
    "requests": "/api/v1/my/requests/page",
    "attendance": "/api/v1/my/attendance/summary",
}
SOURCE = "portal-read-probe"
ID = re.compile(r"[0-9a-f]{32}\Z")
FORMAT = """map $request_method:$uri $portal_read_probe {
    default 0;
    "GET:/api/v1/my/requests/page" 1;
    "GET:/api/v1/my/attendance/summary" 1;
}

log_format portal_read_probe escape=json
    '{"source":"portal-read-probe","request_id":"$request_id","path":"$uri",'
    '"status":"$status","request_time":"$request_time",'
    '"upstream_status":"$upstream_status","upstream_connect_time":"$upstream_connect_time",'
    '"upstream_header_time":"$upstream_header_time","upstream_response_time":"$upstream_response_time"}';

"""
SERVER_MARK = "    server_tokens off;\n"
SERVER_LOG = """    add_header X-HRMS-Measurement-ID $request_id always;
    access_log /dev/stdout portal_read_probe if=$portal_read_probe;
"""
TIMINGS = {
    "request_time": "nginx_request_ms",
    "upstream_connect_time": "upstream_connect_ms",
    "upstream_header_time": "upstream_headers_ms",
    "upstream_response_time": "upstream_response_ms",
}


def prepare_nginx(source, output):
    original = source.read_text()
    api_location = original.partition("    location /api/ {\n")[2].partition("\n    }")[0]
    forwarded = re.findall(r"proxy_set_header\s+X-Request-ID\s+(\S+);", api_location)
    if original.count(SERVER_MARK) != 1 or forwarded != ["$request_id"]:
        raise ValueError("配置形状有变化，请检查代理转发请求编号及服务器入口")
    if "portal_read_probe" in original or "X-HRMS-Measurement-ID" in original:
        raise ValueError("配置已包含采样定义")
    with output.open("x") as dst:
        dst.write(FORMAT + original.replace(SERVER_MARK, SERVER_MARK + SERVER_LOG, 1))
    return 0


def read_objects(paths, *, mixed_logs=False):
    for path in paths:
        with path.open() as lines:
            for line in lines:
                if not line.strip() or (mixed_logs and not line.lstrip().startswith("{")):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    if not mixed_logs:
                        raise
                    continue
                if isinstance(obj, dict):
                    yield obj


def index(rows):
    result = defaultdict(list)
    for row in rows:
        key = row.get("request_id")
        if isinstance(key, str) and ID.fullmatch(key):
            result[key].append(row)
    return result


def seconds_to_ms(value):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        return None
    return round(seconds * 1000, 3) if isfinite(seconds) and 0 <= seconds else None


def correlate(client, nginx, app, repeated_client):
    row = {**client, "nginx": None, "application": None}
    key = row["request_id"]
    status = row["status"]
    path = ROUTES[row["route"]]
    issues = []
    if key is None:
        issues.append("NO_CLIENT_REQUEST_ID")
    elif key in repeated_client:
        issues.append("DUPLICATE_CLIENT_REQUEST_ID")
    else:
        edge = nginx.get(key, [])
        if len(edge) != 1:
            issues.append("NO_NGINX_MATCH" if not edge else "DUPLICATE_NGINX_MATCH")
        elif edge[0].get("path") != path or edge[0].get("status") != str(status):
            issues.append("NGINX_ROUTE_OR_STATUS_MISMATCH")
        else:
            timing = edge[0]
            upstream_fields = ("upstream_status", "upstream_connect_time", "upstream_header_time", "upstream_response_time")
            row["nginx"] = {
                **{dest: seconds_to_ms(timing.get(src)) for src, dest in TIMINGS.items()},
                "upstream_raw": {field: timing.get(field) for field in upstream_fields},
            }
            if status == 200 and (timing.get("upstream_status") != "200"
                                  or any(row["nginx"][field] is None for field in TIMINGS.values())):
                issues.append("INCOMPLETE_NGINX_TIMING")

        service = app.get(key, [])
        if len(service) != 1:
            issues.append("NO_APP_MATCH" if not service else "DUPLICATE_APP_MATCH")
        elif service[0]["path"] != path or (service[0].get("status_code") not in (None, status)):
            issues.append("APP_ROUTE_OR_STATUS_MISMATCH")
        else:
            event = service[0]
            row["application"] = {"app_ms": event["duration_ms"], "status": event.get("status_code")}
            if status == 200 and (event.get("status_code") != 200 or not row.get("app_header_matches")):
                issues.append("INCOMPLETE_APP_TIMING")
    row["correlation_issues"] = issues
    return row


def summarize(rows):
    buckets = defaultdict(list)
    for row in rows:
        buckets[row["target"], row["round"], row["route"]].append(row)
    summaries = []
    for (target, round_number, route), bucket in sorted(buckets.items()):
        available = defaultdict(list)
        for row in bucket:
            for key, value in (row | (row["nginx"] or {}) | (row["application"] or {})).items():
                if key.endswith("_ms") and type(value) in (int, float):
                    available[key].append(value)
        p95 = {key: {"samples": len(values), "ms": sorted(values)[ceil(len(values) * .95) - 1]}
               for key, values in sorted(available.items())}
        summaries.append({
            "target": target, "round": round_number, "route": route,
            "attempted": len(bucket),
            "business_ok": sum(row["business_ok"] for row in bucket),
            "same_as_first_valid_read": sum(row["same_as_first_valid_read"] is True for row in bucket),
            "fully_correlated": sum(not row["correlation_issues"] for row in bucket),
            "p95": p95,
        })
    return summaries


def expected_reads(plan):
    subjects = plan["subjects"]
    concurrency = plan["concurrency"]
    return Counter(
        (target, round_number, route, subject, (subject - 1) // concurrency + 1)
        for round_number, target in enumerate(plan["order"], 1)
        for route in plan["routes"]
        for subject in range(1, subjects + 1)
    )


def join_logs(args):
    objects = list(read_objects([args.client]))
    plans = [row for row in objects if row.get("kind") == "plan"]
    client = [row for row in objects if row.get("kind") == "read"]
    observed = Counter((row["target"], row["round"], row["route"], row["subject"], row["batch"]) for row in client)
    expected = expected_reads(plans[0]) if len(plans) == 1 else Counter()
    complete = len(objects) == len(client) + 1 and bool(expected) and observed == expected
    nginx = index(row for row in read_objects(args.nginx, mixed_logs=True) if row.get("source") == SOURCE)
    app = index(row for row in read_objects(args.app, mixed_logs=True)
                if row.get("logger") == "hrms.api" and row.get("method") == "GET"
                and row.get("path") in ROUTES.values() and type(row.get("duration_ms")) in (int, float))
    repeated = {key for key, count in Counter(row["request_id"] for row in client).items() if count > 1}
    rows = [correlate(row, nginx, app, repeated) for row in client]
    passed = complete and all(row["error"] is None and row["business_ok"]
                              and row["same_as_first_valid_read"] and not row["correlation_issues"] for row in rows)
    print(json.dumps({
        "status": "PASS" if passed else "NEEDS_REVIEW",
        "client_complete": complete,
        "expected_reads": sum(expected.values()),
        "observed_reads": len(rows),
        "summary": summarize(rows),
        "requests": rows,
    }, ensure_ascii=False, indent=2, allow_nan=False))
    return int(not passed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("nginx", help="从仓库 Nginx 配置生成隔离环境专用的副本")
    config.add_argument("source", type=Path)
    config.add_argument("output", type=Path)
    join = commands.add_parser("join", help="合并客户端、Nginx 和应用采样")
    join.add_argument("--client", required=True, type=Path)
    join.add_argument("--nginx", required=True, nargs="+", type=Path)
    join.add_argument("--app", required=True, nargs="+", type=Path)
    args = parser.parse_args()
    if args.command == "nginx":
        return prepare_nginx(args.source, args.output)
    return join_logs(args)


if __name__ == "__main__":
    raise SystemExit(main())
