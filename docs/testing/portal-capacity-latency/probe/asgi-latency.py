"""Run the frozen API in an isolated server container with request timing only."""

import argparse
import ast
import asyncio
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import sys
from time import perf_counter


ROUTE = "/api/v1/my/requests/page"
MARKS = "ABCDEF"
MAX_RECORDS = 10_000
REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
ACTIVE = ContextVar("portal_asgi_timing", default=None)
START = ast.parse("started = time.perf_counter()").body[0]
END = ast.parse("duration = (time.perf_counter() - started) * 1000").body[0]


@dataclass
class Timing:
    marks: dict[str, float] = field(default_factory=dict)
    request_id: str | None = None

    def mark(self, key, now):
        self.marks.setdefault(key, now)


class Probe:
    def __init__(self, control):
        self.control = control
        self.control_used = False
        self.records = []
        self.total = 0
        self.overflow = 0
        self.missing = Counter()
        self.flushed = False
        self.app = None

    async def pause(self):
        if ACTIVE.get() is not None and not self.control_used:
            self.control_used = True
            await asyncio.sleep(0.050)

    def start(self, request):
        now = perf_counter()
        timing = ACTIVE.get()
        if timing is None:
            return now
        request_id = getattr(request.state, "request_id", None)
        if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id):
            timing.request_id = request_id
        timing.mark("B", now)
        return now

    def end(self):
        now = perf_counter()
        timing = ACTIVE.get()
        if timing is not None:
            timing.mark("C", now)
        return now

    def store(self, timing):
        self.total += 1
        self.missing.update(key for key in MARKS if key not in timing.marks)
        if timing.request_id is None:
            self.missing["request_id"] += 1
        if len(self.records) == MAX_RECORDS:
            self.overflow += 1
            return
        origin = timing.marks["A"]
        marks_ms = {key: round((value - origin) * 1000, 3) for key, value in timing.marks.items()}
        self.records.append({"kind": "portal-asgi-timing", "path": ROUTE,
                             "request_id": timing.request_id, "ms_since_a": marks_ms})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            async def lifespan_send(message):
                if message["type"] in ("lifespan.shutdown.complete", "lifespan.shutdown.failed"):
                    self.flush()
                await send(message)

            return await self.app(scope, receive, lifespan_send)
        if scope["type"] != "http" or scope["method"] != "GET" or scope["path"] != ROUTE:
            return await self.app(scope, receive, send)

        started = perf_counter()
        timing = Timing()
        timing.mark("A", started)
        token = ACTIVE.set(timing)

        async def timed_send(message):
            if message["type"] == "http.response.start":
                timing.mark("D", perf_counter())
                await send(message)
                timing.mark("E", perf_counter())
                return
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                timing.mark("F", perf_counter())

        try:
            return await self.app(scope, receive, timed_send)
        finally:
            ACTIVE.reset(token)
            self.store(timing)

    def flush(self):
        if self.flushed:
            return
        self.flushed = True
        for row in self.records:
            print(json.dumps(row, separators=(",", ":"), allow_nan=False))
        print(json.dumps({
            "kind": "portal-asgi-timing-summary",
            "path": ROUTE,
            "observed": self.total,
            "buffered": len(self.records),
            "overflow": self.overflow,
            "missing": {key: self.missing[key] for key in (*MARKS, "request_id")},
            "control": self.control,
            "control_used": self.control_used,
        }, separators=(",", ":"), allow_nan=False), flush=True)


def install_hooks(source, filename, control):
    tree = ast.parse(source, filename=filename)
    functions = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef)
                 and node.name == "request_context"]
    if len(functions) != 1:
        raise RuntimeError("expected exactly one request_context definition")
    function = functions[0]
    anchors = []
    for pattern in (START, END):
        indices = [i for i, statement in enumerate(function.body) if ast.dump(statement) == ast.dump(pattern)]
        if len(indices) != 1:
            raise RuntimeError("expected one exact normal-path timing anchor")
        anchors.append(indices[0])
    start_index, end_index = anchors
    if start_index >= end_index:
        raise RuntimeError("request_context timing anchors are out of order")

    start = function.body[start_index]
    start.value = ast.copy_location(ast.parse("_uat02_probe.start(request)", mode="eval").body, start.value)
    end_call = function.body[end_index].value.left.left
    function.body[end_index].value.left.left = ast.copy_location(
        ast.parse("_uat02_probe.end()", mode="eval").body, end_call,
    )

    if control:
        insert_at = {"A-B": start_index, "B-C": start_index + 1, "C-D": end_index + 1}[control]
        pause = ast.parse("await _uat02_probe.pause()").body[0]
        function.body.insert(insert_at, ast.copy_location(pause, function.body[insert_at - 1]))

    return compile(ast.fix_missing_locations(tree), filename, "exec")


def load_api(probe, expected_sha256):
    spec = importlib.util.find_spec("app.main")
    if spec is None or spec.origin is None or "app.main" in sys.modules:
        raise RuntimeError("expected an unloaded, frozen app.main source file")
    source = Path(spec.origin).read_bytes()
    if sha256(source).hexdigest() != expected_sha256:
        raise RuntimeError("app.main source SHA-256 differs from the declared frozen revision")
    code = install_hooks(source, spec.origin, probe.control)
    module = importlib.util.module_from_spec(spec)
    module._uat02_probe = probe
    sys.modules[spec.name] = module
    exec(code, module.__dict__)
    return module.app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated", action="store_true", required=True)
    parser.add_argument("--app-main-sha256", required=True)
    parser.add_argument("--control", choices=("A-B", "B-C", "C-D"))
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{64}", args.app_main_sha256):
        parser.error("--app-main-sha256 must be a lowercase SHA-256 digest")

    import uvicorn

    probe = Probe(args.control)
    probe.app = load_api(probe, args.app_main_sha256)
    try:
        uvicorn.run(probe, host="0.0.0.0", port=8000, interface="asgi3", workers=1)
    finally:
        probe.flush()


if __name__ == "__main__":
    main()
