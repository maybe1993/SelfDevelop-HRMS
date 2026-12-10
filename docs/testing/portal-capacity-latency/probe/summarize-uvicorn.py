"""Join isolated protocol timings to the existing three-layer UAT-02 records."""

import argparse
from collections import defaultdict
from importlib import import_module
import json
from math import ceil, isfinite
from pathlib import Path

from collect import ID, index, read_objects


protocol = import_module("uvicorn-latency")
ROUTE = protocol.asgi.ROUTE
CONTROL_SEGMENTS = {"S-A": "S→A", "D-H0": "D→H0"}


def elapsed_summary(values):
    ordered = sorted(values)
    return {
        "n": len(ordered),
        **{f"p{p}_ms": round(ordered[ceil(len(ordered) * p / 100) - 1], 3) if ordered else None
           for p in (50, 95, 100)},
    }


def compare(row, events):
    if (row["status"] != 200 or row["error"] is not None or not row["business_ok"]
            or row["same_as_first_valid_read"] is not True or row["correlation_issues"]):
        return "HTTP_OR_THREE_LAYER_CHECK", None
    if len(events) != 1:
        return "MISSING_PROBE_ID" if not events else "DUPLICATE_PROBE_ID", None
    event = events[0]
    asgi = event.get("ms_since_a", {})
    uvicorn = event.get("protocol_ms_since_a", {})
    if (event["path"] != ROUTE or set(asgi) != set(protocol.asgi.MARKS)
            or set(uvicorn) != set(protocol.PROTOCOL_MARKS)):
        return "PATH_OR_MARKS", None
    marks = {**asgi, **uvicorn}
    values = [marks[mark] for mark in protocol.ALL_MARKS]
    if (marks["A"] != 0 or any(type(value) not in (int, float) or not isfinite(value) for value in values)
            or any(a > b for a, b in zip(values, values[1:]))):
        return "MARK_ORDER", None
    if abs(marks["C"] - marks["B"] - row["application"]["app_ms"]) >= .012:
        return "ASGI_APP_CLOCK_MISMATCH", None

    edge = row["nginx"]
    after_connect = edge["upstream_headers_ms"] - edge["upstream_connect_ms"]
    in_uvicorn = marks["H1"] - marks["R"]
    intervals = {
        "http": row["client_http_ms"],
        "upstream_headers": edge["upstream_headers_ms"],
        "upstream_connect": edge["upstream_connect_ms"],
        "A→D": marks["D"],
        "R→H1": in_uvicorn,
        # Different duration endpoints. Keep signed and do not assign it to either leg.
        "upstream_header_minus_connect_minus_R_to_H1": after_connect - in_uvicorn,
    }
    intervals.update({f"{a}→{b}": marks[b] - marks[a] for a, b
                      in zip(protocol.ALL_MARKS, protocol.ALL_MARKS[1:])})
    return None, intervals


def load_probe(log, control, expected):
    rows = list(read_objects([log]))
    samples = [row for row in rows if row.get("kind") == "portal-asgi-timing"]
    asgi_summaries = [row for row in rows if row.get("kind") == "portal-asgi-timing-summary"]
    protocol_summaries = [row for row in rows if row.get("kind") == "portal-uvicorn-timing-summary"]
    valid = len(rows) == expected + 2 and len(samples) == expected
    for check in (asgi_summaries, protocol_summaries):
        valid &= len(check) == 1
    indexed = index(samples)
    valid &= len(indexed) == expected
    if not valid:
        return indexed, False

    asgi = asgi_summaries[0]
    server = protocol_summaries[0]
    missing = {key: 0 for key in (*protocol.asgi.MARKS, "request_id")}
    clock = [server[key] for key in ("clock_start", "clock_end")]
    valid = (
        asgi["observed"] == asgi["buffered"] == expected and asgi["overflow"] == 0
        and asgi["missing"] == missing and asgi["control"] is None and asgi["control_used"] is False
        and asgi["path"] == server["path"] == ROUTE
        and server["mark_counts"] == dict.fromkeys(protocol.PROTOCOL_MARKS, expected)
        and server["missing"] == dict.fromkeys(protocol.PROTOCOL_MARKS, 0)
        and server["duplicate_marks"] == 0
        and server["control"] == control and server["control_used"] is (control is not None)
        and all(item["samples"] == 32 and item["outside_bracket"] == 0 and item["max_bracket_ns"] >= 0
                for item in clock)
    )
    return indexed, valid


def summarize(logs, stages, control):
    expected_total = sum(expected for _, expected, _ in stages)
    issues = []
    events, seen = {}, defaultdict(set)
    for target, log in logs.items():
        events[target], valid = load_probe(log, control, expected_total)
        if not valid:
            issues.append({"target": target, "issue": "PROBE_FLUSH_OR_COUNT"})

    groups = {}
    for stage, expected, source in stages:
        content = json.loads(source.read_text())
        if content["status"] != "PASS" or content["client_complete"] is not True:
            issues.append({"stage": stage, "issue": "INCOMPLETE_THREE_LAYER_STAGE"})
        by_target = defaultdict(list)
        for row in content["requests"]:
            if row["route"] != "requests":
                continue
            request_id = row["request_id"]
            target = row["target"]
            if (target not in events or not isinstance(request_id, str)
                    or not ID.fullmatch(request_id) or request_id in seen[target]):
                issues.append({"stage": stage, "issue": "UNKNOWN_TARGET_OR_INVALID_CLIENT_ID"})
                continue
            seen[target].add(request_id)
            error, timed = compare(row, events[target].get(request_id, ()))
            if error:
                issues.append({"stage": stage, "target": target, "request_id": request_id, "issue": error})
            else:
                by_target[target].append((request_id, timed))

        group = {}
        for target in logs:
            matched = sorted(by_target[target], key=lambda pair: (-pair[1]["http"], pair[0]))
            if len(matched) != expected:
                issues.append({"stage": stage, "target": target, "issue": "MATCHED_COUNT"})
            if not matched:
                continue
            if control and max(row[CONTROL_SEGMENTS[control]] for _, row in matched) < 47:
                issues.append({"stage": stage, "target": target, "issue": "CONTROL_BELOW_47_MS"})
            tail = matched[:ceil(len(matched) * .05)]
            fields = matched[0][1]
            group[target] = {
                "expected": expected,
                "matched": len(matched),
                "all": {field: elapsed_summary(row[field] for _, row in matched) for field in fields},
                "slowest_five_percent": {
                    field: elapsed_summary(row[field] for _, row in tail) for field in fields
                },
                "slowest_five_percent_request_ids": [request_id for request_id, _ in tail],
            }
        groups[stage] = group

    for target in events:
        if seen[target] != set(events[target]):
            issues.append({"target": target, "issue": "UNMATCHED_PROBE_IDS"})
    return {"status": "NEEDS_REVIEW" if issues else "PASS", "control": control, "groups": groups, "issues": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", action="append", nargs=2, metavar=("TARGET", "JSONL"), required=True)
    parser.add_argument("--stage", action="append", nargs=3,
                        metavar=("NAME", "EXPECTED_PER_TARGET", "CORRELATED_JSON"), required=True)
    parser.add_argument("--control", choices=protocol.CONTROLS)
    args = parser.parse_args()
    logs = {target: Path(path) for target, path in args.log}
    stages = [(name, int(number), Path(path)) for name, number, path in args.stage]
    if len(logs) != len(args.log) or len({name for name, _, _ in stages}) != len(stages):
        parser.error("target and stage names must be unique")
    if any(expected <= 0 for _, expected, _ in stages) or (args.control and len(stages) != 1):
        parser.error("stages require a positive expected count and controls require one stage")
    report = summarize(logs, stages, args.control)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return int(report["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
