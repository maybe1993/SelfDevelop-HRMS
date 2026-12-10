"""仅在隔离 API 进程拆分本人申请 B–C 时间。"""

import argparse
import asyncio
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from hashlib import sha256
from importlib import util
import json
from pathlib import Path
import sys
from time import perf_counter


ASGI_SHA256 = "5c349ee886a2cc79fb5495ab79dc9609a0ccb0f314eeeda190f335160a98d675"
PROBE_PATH = Path(__file__).with_name("asgi-latency.py")
MAX_SPANS = 256
REQUEST = ContextVar("portal_db_timing", default=None)
IN_CHECKOUT = ContextVar("portal_db_in_checkout", default=False)
KINDS = ("checkout", "queue_wait", "cursor_execute")


def load_asgi():
    if sha256(PROBE_PATH.read_bytes()).hexdigest() != ASGI_SHA256:
        raise RuntimeError("pinned ASGI probe SHA-256 mismatch")
    spec = util.spec_from_file_location("uat02_asgi", PROBE_PATH)
    module = util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def merge(spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            left, right = merged[-1]
            merged[-1] = (left, max(right, end))
        else:
            merged.append((start, end))
    return merged


def length(spans):
    return sum(end - start for start, end in spans)


@dataclass
class Sample:
    spans: dict = field(default_factory=lambda: {key: [] for key in KINDS})
    active_queries: dict = field(default_factory=dict)
    over_limit: bool = False
    errors: Counter = field(default_factory=Counter)
    control_used: str | None = None

    def record(self, kind, started):
        ended = perf_counter()
        if len(self.spans[kind]) < MAX_SPANS:
            self.spans[kind].append((started, ended))
        else:
            self.over_limit = True

    def result(self, started, ended):
        inside = {}
        counts = {}
        for kind, spans in self.spans.items():
            clipped = [(max(started, low), min(ended, high))
                       for low, high in spans if started < high and low < ended]
            counts[kind] = len(clipped)
            inside[kind] = merge(clipped)

        checkout = length(inside["checkout"])
        queue = length(inside["queue_wait"])
        cursor = length(inside["cursor_execute"])
        covered = length(merge(inside["checkout"] + inside["cursor_execute"]))
        with_queue = length(merge(inside["checkout"] + inside["queue_wait"]))
        timings = {
            "bc": ended - started,
            "queue_wait": queue,
            "checkout_excluding_queue": max(0, checkout - queue),
            "cursor_execute_excluding_checkout": max(0, covered - checkout),
            "other": max(0, ended - started - covered),
            "checkout_cursor_overlap": max(0, checkout + cursor - covered),
        }
        issues = dict(self.errors)
        if self.active_queries:
            issues["unclosed_cursor"] = len(self.active_queries)
        if self.over_limit:
            issues["span_limit"] = 1
        if with_queue - checkout > 1e-9:
            issues["queue_outside_checkout"] = 1
        if checkout + cursor - covered > 1e-9:
            issues["checkout_cursor_overlap"] = 1
        if not counts["checkout"] or not counts["cursor_execute"]:
            issues["missing_db_work"] = 1
        elif inside["checkout"][0][1] > inside["cursor_execute"][0][0]:
            issues["first_cursor_preceded_checkout_end"] = 1
        return {"ms": {key: round(value * 1000, 3) for key, value in timings.items()},
                "counts": counts, "issues": issues, "control_used": self.control_used}


def install_database_probe(probe, database):
    from sqlalchemy import event
    from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool
    from sqlalchemy.util.concurrency import await_only
    from sqlalchemy.util.queue import AsyncAdaptedQueue

    original_create = database._create_engine

    def begin_cursor(_conn, _cursor, _query, _parameters, context, _many):
        sample = REQUEST.get()
        if sample is not None and not IN_CHECKOUT.get():
            context_id = id(context)
            if context_id in sample.active_queries:
                sample.errors["duplicate_cursor_start"] += 1
            if len(sample.active_queries) < MAX_SPANS:
                sample.active_queries[context_id] = perf_counter()
                if probe.mark_control(sample, "cursor"):
                    await_only(asyncio.sleep(.050))
            else:
                sample.over_limit = True

    def end_query(context, *, failed=False):
        sample = REQUEST.get()
        if sample is None or IN_CHECKOUT.get():
            return
        started = sample.active_queries.pop(id(context), None)
        if started is None:
            # Errors during checkout or other operations have no cursor start.
            if not failed:
                sample.errors["missing_cursor_start"] += 1
            return
        if failed:
            sample.errors["cursor_error"] += 1
        sample.record("cursor_execute", started)

    def end_cursor(_conn, _cursor, _query, _parameters, context, _many):
        end_query(context)

    def error(context):
        end_query(context.execution_context, failed=True)

    @wraps(original_create)
    def create(*, serving=False):
        engine = original_create(serving=serving)
        sync = engine.sync_engine
        pool = sync.pool
        if type(pool) is AsyncAdaptedQueuePool and type(pool._pool) is AsyncAdaptedQueue:
            queue = pool._pool
            original_get = queue.get

            @wraps(original_get)
            def queue_get(block=True, timeout=None):
                sample = REQUEST.get()
                if sample is None:
                    return original_get(block, timeout)
                control = probe.mark_control(sample, "queue")
                if not control and not (block and queue.empty()):
                    return original_get(block, timeout)
                started = perf_counter()
                try:
                    if control:
                        await_only(asyncio.sleep(.050))
                    return original_get(block, timeout)
                finally:
                    sample.record("queue_wait", started)

            queue.get = queue_get
        elif serving or type(pool) is not NullPool:
            raise RuntimeError("unexpected pool type in frozen database engine")

        raw_connection = sync.raw_connection

        @wraps(raw_connection)
        def checkout():
            sample = REQUEST.get()
            if sample is None:
                return raw_connection()
            if sync.pool is not pool:
                sample.errors["untracked_pool_replacement"] += 1
            started = perf_counter()
            token = IN_CHECKOUT.set(True)
            try:
                if probe.mark_control(sample, "checkout"):
                    await_only(asyncio.sleep(.050))
                return raw_connection()
            except BaseException:
                sample.errors["checkout_error"] += 1
                raise
            finally:
                IN_CHECKOUT.reset(token)
                sample.record("checkout", started)

        sync.raw_connection = checkout
        event.listen(sync, "before_cursor_execute", begin_cursor)
        event.listen(sync, "after_cursor_execute", end_cursor)
        event.listen(sync, "handle_error", error)
        return engine

    database._create_engine = create


def make_probe(asgi, control):
    class DatabaseProbe(asgi.Probe):
        def __init__(self):
            super().__init__("B-C" if control == "other" else None)
            self.db_control_used = False
            self.invalid_samples = 0

        def mark_control(self, sample, choice):
            if control != choice or self.db_control_used:
                return False
            self.db_control_used = True
            sample.control_used = choice
            return True

        async def pause(self):
            sample = REQUEST.get()
            if sample is not None and self.mark_control(sample, "other"):
                await super().pause()

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http" or scope["method"] != "GET" or scope["path"] != asgi.ROUTE:
                return await super().__call__(scope, receive, send)
            token = REQUEST.set(Sample())
            try:
                return await super().__call__(scope, receive, send)
            finally:
                REQUEST.reset(token)

        def store(self, timing):
            previous_count = len(self.records)
            super().store(timing)
            if "B" not in timing.marks or "C" not in timing.marks:
                self.invalid_samples += 1
                return
            sample = REQUEST.get()
            detail = sample.result(timing.marks["B"], timing.marks["C"])
            self.invalid_samples += bool(detail["issues"])
            if len(self.records) > previous_count:
                self.records[-1]["db_bc"] = detail

        def flush(self):
            if self.flushed:
                return
            super().flush()
            print(json.dumps({"kind": "portal-db-timing-summary", "path": asgi.ROUTE,
                              "observed": self.total, "buffered": len(self.records),
                              "overflow": self.overflow, "invalid_samples": self.invalid_samples,
                              "control": control, "control_used": self.db_control_used},
                             separators=(",", ":"), allow_nan=False), flush=True)

    return DatabaseProbe()


def source(module, expected):
    spec = util.find_spec(module)
    if spec is None or spec.origin is None or module in sys.modules:
        raise RuntimeError(f"expected an unloaded frozen source for {module}")
    contents = Path(spec.origin).read_bytes()
    if sha256(contents).hexdigest() != expected:
        raise RuntimeError(f"source SHA-256 mismatch for {module}")
    return contents, spec.origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated", action="store_true", required=True)
    parser.add_argument("--app-main-sha256", required=True)
    parser.add_argument("--app-db-sha256", required=True)
    parser.add_argument("--control", choices=("queue", "checkout", "cursor", "other"))
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()

    import sqlalchemy

    if sqlalchemy.__version__ != "2.0.36":
        raise RuntimeError("expected SQLAlchemy 2.0.36")
    asgi = load_asgi()
    source("app.core.db", args.app_db_sha256)
    contents, filename = source("app.main", args.app_main_sha256)
    if args.check_only:
        asgi.install_hooks(contents, filename, "B-C" if args.control == "other" else None)
        print("PASS")
        return

    from app.core import db
    import uvicorn

    probe = make_probe(asgi, args.control)
    install_database_probe(probe, db)
    probe.app = asgi.load_api(probe, args.app_main_sha256)
    try:
        uvicorn.run(probe, host="0.0.0.0", port=8000, interface="asgi3", workers=1)
    finally:
        probe.flush()


if __name__ == "__main__":
    main()
