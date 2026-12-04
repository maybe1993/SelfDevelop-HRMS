"""通过持久 HTTP/1.1 连接读取两个员工自助接口。"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from time import perf_counter_ns
from urllib.parse import urlsplit

import h11


PATHS = {
    "requests": "/api/v1/my/requests/page",
    "attendance": "/api/v1/my/attendance/summary",
}
ID = re.compile(r"[0-9a-f]{32}\Z")
COOKIE = re.compile(r"[A-Za-z0-9_-]+\Z")
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def elapsed_ms(start, end):
    return round((end - start) / 1_000_000, 3)


@dataclass(frozen=True)
class Target:
    hostname: str
    port: int
    host_header: str


class Connection:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.http = h11.Connection(h11.CLIENT)

    def close(self):
        self.writer.close()

    async def receive(self):
        while True:
            event = self.http.next_event()
            if event is not h11.NEED_DATA:
                return event
            self.http.receive_data(await self.reader.read(65536))

    def prepare(self, request):
        return self.http.send(request) + self.http.send(h11.EndOfMessage())

    async def read(self, packet, release, timeout):
        received = None
        body = bytearray()
        row = {
            "status": None,
            "request_id": None,
            "app_header_matches": None,
            "client_headers_ms": None,
            "error": None,
        }
        started = perf_counter_ns()
        try:
            async with asyncio.timeout(timeout):
                self.writer.write(packet)
                await self.writer.drain()
                while True:
                    event = await self.receive()
                    if isinstance(event, h11.Response):
                        headers = dict(event.headers)
                        received = perf_counter_ns()
                        row["status"] = event.status_code
                        edge_id = headers.get(b"x-hrms-measurement-id", b"").decode("ascii", "replace")
                        row["request_id"] = edge_id if ID.fullmatch(edge_id) else None
                        app_id = headers.get(b"x-request-id")
                        row["app_header_matches"] = app_id == edge_id.encode("ascii") if app_id and row["request_id"] else None
                    elif isinstance(event, h11.Data):
                        body.extend(event.data)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise ValueError("response exceeds size limit")
                    elif isinstance(event, h11.EndOfMessage):
                        break
                    elif not isinstance(event, h11.InformationalResponse):
                        raise ConnectionError("connection closed before complete response")
        except (OSError, TimeoutError, h11.ProtocolError, ValueError) as exc:
            row["error"] = type(exc).__name__
            self.close()

        ended = perf_counter_ns()
        if row["error"] is None:
            if self.http.our_state is h11.DONE and self.http.their_state is h11.DONE:
                self.http.start_next_cycle()
            else:
                self.close()
        row.update(
            client_send_delay_ms=elapsed_ms(release, started),
            client_http_ms=elapsed_ms(started, ended),
            client_wave_ms=elapsed_ms(release, ended),
            client_headers_ms=elapsed_ms(started, received) if received is not None else None,
        )
        return row, body


def load_scenario(path):
    config = json.loads(path.read_bytes())
    period = config["period"]
    if not re.fullmatch(r"\d{4}-\d{2}", period):
        raise ValueError("invalid period")
    date.fromisoformat(period + "-01")

    targets = {}
    for name, value in config["origins"].items():
        url = urlsplit(value)
        if (not url.hostname or url.scheme != "http" or url.path not in ("", "/")
                or url.username is not None or url.query or url.fragment):
            raise ValueError("each origin must be a bare isolated HTTP origin")
        url.netloc.encode("ascii")
        targets[name] = Target(url.hostname, url.port or 80, url.netloc)
    if not targets:
        raise ValueError("at least one origin is required")

    subjects = config["subjects"]
    if not isinstance(subjects, list) or not 1 <= len(subjects) <= 200:
        raise ValueError("provide between 1 and 200 subjects")
    for name in targets:
        cookies = [subject["cookies"][name] for subject in subjects]
        if any(not isinstance(cookie, str) or not COOKIE.fullmatch(cookie) for cookie in cookies):
            raise ValueError("invalid session value")
        if len(set(cookies)) != len(subjects):
            raise ValueError("each subject requires an independent session per origin")
    return period, targets, subjects


def project(rows, fields):
    return [{key: row[key] for key in fields} for row in rows]


def check_body(route, payload, expected, period):
    if route == "requests":
        page = expected["requests"]
        fields = ("instance_id", "title", "business_type", "status")
        return (
            payload["page"] == 1
            and payload["page_size"] == 20
            and payload["total"] == page["total"]
            and project(payload["items"], fields) == page["items"]
        )
    return (
        payload["period"] == period
        and project(payload["days"], ("work_date", "actual_minutes")) == expected["attendance"]
    )


def verify(row, body, route, subject, period, fingerprints, key):
    row["business_ok"] = False
    row["same_as_first_valid_read"] = None
    if row["error"] is not None or row["status"] != 200:
        return
    try:
        payload = json.loads(body)
        row["business_ok"] = check_body(route, payload, subject, period)
        if row["business_ok"]:
            normalized = json.dumps(payload, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
            digest = sha256(normalized).digest()
            row["same_as_first_valid_read"] = fingerprints.setdefault(key, digest) == digest
    except (ValueError, KeyError, TypeError) as exc:
        row["error"] = type(exc).__name__


async def probe(args, period, targets, subjects, order):
    routes = list(PATHS) if args.route == "both" else [args.route]
    channels = {}
    fingerprints = {}
    failed = False
    print(json.dumps({
        "kind": "plan", "order": order, "routes": routes,
        "subjects": len(subjects), "concurrency": args.concurrency,
    }), flush=True)

    async def prepared(name, slot, route):
        target = targets[name]
        key = name, slot
        connection = channels.get(key)
        connect_ms = None
        if connection is None or connection.writer.is_closing() or connection.reader.at_eof():
            if connection is not None:
                connection.close()
            start = perf_counter_ns()
            try:
                async with asyncio.timeout(args.timeout):
                    conn = Connection(*await asyncio.open_connection(target.hostname, target.port))
            except (OSError, TimeoutError) as exc:
                return None, None, elapsed_ms(start, perf_counter_ns()), type(exc).__name__
            connect_ms = elapsed_ms(start, perf_counter_ns())
            channels[key] = connection = conn
        query = "page=1&page_size=20" if route == "requests" else f"period={period}"
        request = h11.Request(
            method="GET", target=f"{PATHS[route]}?{query}",
            headers=[
                ("Host", target.host_header),
                ("Cookie", "session_id=" + subjects[slot]["cookies"][name]),
                ("Accept", "application/json"),
                ("Accept-Encoding", "identity"),
            ],
        )
        return connection, connection.prepare(request), connect_ms, None

    async def measured(entry, release):
        connection, packet, connect_ms, error = entry
        if error is not None:
            row, body = {"status": None, "request_id": None, "error": error}, b""
        else:
            row, body = await connection.read(packet, release, args.timeout)
        row["client_connect_ms"] = connect_ms
        return row, body

    try:
        for round_number, name in enumerate(order, 1):
            for route in routes:
                for batch, start in enumerate(range(0, len(subjects), args.concurrency), 1):
                    slots = list(range(start, min(start + args.concurrency, len(subjects))))
                    requests = await asyncio.gather(*(prepared(name, slot, route) for slot in slots))
                    release = perf_counter_ns()
                    outcomes = await asyncio.gather(*(measured(entry, release) for entry in requests))
                    for slot, (row, body) in zip(slots, outcomes, strict=True):
                        verify(row, body, route, subjects[slot], period, fingerprints, (slot, route))
                        row.update(kind="read", target=name, round=round_number, batch=batch, route=route, subject=slot + 1)
                        print(json.dumps(row, allow_nan=False))
                        if not (row["business_ok"] and row["same_as_first_valid_read"]
                                and row["error"] is None and row["request_id"] and row["app_header_matches"]):
                            failed = True
                    sys.stdout.flush()
                    if start + args.concurrency < len(subjects) and args.batch_gap_ms:
                        await asyncio.sleep(args.batch_gap_ms / 1000)
    finally:
        for connection in channels.values():
            connection.close()
        await asyncio.gather(*(conn.writer.wait_closed() for conn in channels.values()), return_exceptions=True)
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--batch-gap-ms", type=int, default=100)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--order", help="逗号分隔的目标名，例如 a,b,b,a，默认逐个读取场景中的目标")
    parser.add_argument("--route", choices=(*PATHS, "both"), default="both")
    args = parser.parse_args()
    try:
        period, targets, subjects = load_scenario(args.scenario)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(f"场景文件无效（{type(exc).__name__}）")
    order = args.order.split(",") if args.order else list(targets)
    if any(name not in targets for name in order):
        parser.error("读取顺序包含未知目标")
    if not 1 <= args.concurrency <= len(subjects) or args.timeout < 1 or args.batch_gap_ms < 0:
        parser.error("并发数、超时或间隔不在有效范围")
    return int(asyncio.run(probe(args, period, targets, subjects, order)))


if __name__ == "__main__":
    raise SystemExit(main())
