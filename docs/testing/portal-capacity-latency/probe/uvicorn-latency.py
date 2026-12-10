"""Run the frozen API with timing hooks in its isolated httptools HTTP protocol."""

import argparse
import ast
from collections import Counter
from contextvars import ContextVar
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re
from time import CLOCK_MONOTONIC, clock_gettime, get_clock_info, perf_counter


asgi = import_module("asgi-latency")
SCOPE_KEY = "hrms.uat02.protocol_timing"
ACTIVE_PROTOCOL = ContextVar("portal_protocol_timing", default=None)
PROTOCOL_MARKS = ("R", "P", "Q", "S", "H0", "H1")
ALL_MARKS = ("R", "P", "Q", "S", "A", "B", "C", "D", "H0", "H1", "E", "F")
CONTROLS = ("S-A", "D-H0")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def clock_check():
    """Bracket perf_counter with explicit reads of the same Linux monotonic clock."""
    windows = []
    misses = 0
    for _ in range(32):
        before = clock_gettime(CLOCK_MONOTONIC)
        measured = perf_counter()
        after = clock_gettime(CLOCK_MONOTONIC)
        windows.append(after - before)
        misses += not before <= measured <= after
    return {
        "samples": len(windows),
        "outside_bracket": misses,
        "max_bracket_ns": round(max(windows) * 1e9),
        "resolution_ns": round(get_clock_info("perf_counter").resolution * 1e9),
    }


class ProtocolProbe(asgi.Probe):
    def __init__(self, control):
        super().__init__(None)
        self.protocol_control = control
        self.protocol_control_used = False
        self.counts = Counter()
        self.protocol_missing = Counter()
        self.clock_at_start = clock_check()
        if self.clock_at_start["outside_bracket"]:
            raise RuntimeError("perf_counter and CLOCK_MONOTONIC failed the startup bracket check")

    def headers_complete(self, scope, received, parsed):
        if scope["method"] == "GET" and scope["path"] == asgi.ROUTE:
            scope[SCOPE_KEY] = {"R": received, "P": parsed}
            self.counts.update(("R", "P"))

    def mark_protocol(self, scope, mark):
        marks = scope.get(SCOPE_KEY)
        if marks is None:
            return
        if mark in marks:
            self.counts["duplicate_marks"] += 1
            return
        marks[mark] = perf_counter()
        self.counts[mark] += 1

    def take_control(self, scope, segment):
        if (self.protocol_control == segment and not self.protocol_control_used
                and SCOPE_KEY in scope):
            self.protocol_control_used = True
            return True
        return False

    async def __call__(self, scope, receive, send):
        token = ACTIVE_PROTOCOL.set(scope.get(SCOPE_KEY))
        try:
            return await super().__call__(scope, receive, send)
        finally:
            ACTIVE_PROTOCOL.reset(token)

    def store(self, timing):
        marks = ACTIVE_PROTOCOL.get()
        self.protocol_missing.update(mark for mark in PROTOCOL_MARKS if marks is None or mark not in marks)
        previous_count = len(self.records)
        super().store(timing)
        if len(self.records) > previous_count:
            origin = timing.marks["A"]
            self.records[-1]["protocol_ms_since_a"] = {
                key: round((value - origin) * 1000, 3) for key, value in (marks or {}).items()
            }

    def flush(self):
        if self.flushed:
            return
        clock_at_end = clock_check()
        super().flush()
        print(json.dumps({
            "kind": "portal-uvicorn-timing-summary",
            "path": asgi.ROUTE,
            "mark_counts": {mark: self.counts[mark] for mark in PROTOCOL_MARKS},
            "missing": {mark: self.protocol_missing[mark] for mark in PROTOCOL_MARKS},
            "duplicate_marks": self.counts["duplicate_marks"],
            "clock_start": self.clock_at_start,
            "clock_end": clock_at_end,
            "control": self.protocol_control,
            "control_used": self.protocol_control_used,
        }, separators=(",", ":"), allow_nan=False), flush=True)


def splice(method, anchor, replacement, *, replace=False):
    """Place instrumentation at one exact statement in a locked protocol method."""
    pattern = [ast.dump(node) for node in ast.parse(anchor).body]
    sites = []
    for parent in ast.walk(method):
        for _, statements in ast.iter_fields(parent):
            if isinstance(statements, list):
                sites.extend((statements, i) for i, node in enumerate(statements)
                             if isinstance(node, ast.stmt)
                             and [ast.dump(item) for item in statements[i:i + len(pattern)]] == pattern)
    if len(sites) != 1:
        raise RuntimeError(f"expected one exact protocol anchor in {method.name}")
    block, index = sites[0]
    insert = ast.parse(replacement).body
    block[index:index + (len(pattern) if replace else 0)] = [ast.copy_location(node, block[index]) for node in insert]


def compile_protocol_hooks(source, filename):
    tree = ast.parse(source, filename=filename)
    hooks = {}
    for class_name, method_names in (
        ("HttpToolsProtocol", ("data_received", "on_headers_complete", "on_response_complete")),
        ("RequestResponseCycle", ("run_asgi", "send")),
    ):
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name]
        if len(classes) != 1:
            raise RuntimeError(f"expected one protocol class {class_name}")
        for method_name in method_names:
            methods = [node for node in classes[0].body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and node.name == method_name]
            if len(methods) != 1:
                raise RuntimeError(f"expected one protocol method {class_name}.{method_name}")
            hooks[class_name, method_name] = methods[0]

    receive = hooks["HttpToolsProtocol", "data_received"]
    splice(receive, "self._unset_keepalive_if_required()", "self._uat02_received = _uat02_now()")
    headers_complete = hooks["HttpToolsProtocol", "on_headers_complete"]
    splice(headers_complete, "http_version = self.parser.get_http_version()", "_uat02_parsed = _uat02_now()")
    splice(headers_complete, "existing_cycle = self.cycle",
           "_uat02_protocol.headers_complete(self.scope, self._uat02_received, _uat02_parsed)")
    splice(headers_complete, "task = self.loop.create_task(self.cycle.run_asgi(app))",
           "_uat02_protocol.mark_protocol(self.cycle.scope, 'Q')")
    splice(hooks["HttpToolsProtocol", "on_response_complete"], "task = self.loop.create_task(cycle.run_asgi(app))",
           "_uat02_protocol.mark_protocol(cycle.scope, 'Q')")

    splice(hooks["RequestResponseCycle", "run_asgi"], "result = await app(self.scope, self.receive, self.send)",
           "_uat02_protocol.mark_protocol(self.scope, 'S')\n"
           "if _uat02_protocol.take_control(self.scope, 'S-A'):\n"
           "    await asyncio.sleep(0.050)")
    splice(hooks["RequestResponseCycle", "send"],
           'content.append(b"\\r\\n")\nself.transport.write(b"".join(content))',
           'content.append(b"\\r\\n")\n'
           '_uat02_header = b"".join(content)\n'
           "if _uat02_protocol.take_control(self.scope, 'D-H0'):\n"
           "    await asyncio.sleep(0.050)\n"
           "_uat02_protocol.mark_protocol(self.scope, 'H0')\n"
           "self.transport.write(_uat02_header)\n"
           "_uat02_protocol.mark_protocol(self.scope, 'H1')", replace=True)

    future = ast.parse("from __future__ import annotations").body[0]
    return {
        key: compile(ast.fix_missing_locations(ast.Module(body=[future, method], type_ignores=[])), filename, "exec")
        for key, method in hooks.items()
    }


def install_protocol(probe, expected_sha256):
    import uvicorn
    from uvicorn.protocols.http import httptools_impl
    from uvicorn.protocols.http.auto import AutoHTTPProtocol

    if uvicorn.__version__ != "0.34.0" or AutoHTTPProtocol is not httptools_impl.HttpToolsProtocol:
        raise RuntimeError("the frozen image must select Uvicorn 0.34.0 httptools with http=auto")
    source = Path(httptools_impl.__file__).read_bytes()
    actual_sha256 = sha256(source).hexdigest()
    if actual_sha256 != expected_sha256:
        raise RuntimeError("Uvicorn protocol source SHA-256 differs from the declared frozen image")
    methods = compile_protocol_hooks(source, httptools_impl.__file__)
    namespace = {**vars(httptools_impl), "_uat02_protocol": probe, "_uat02_now": perf_counter}
    for (class_name, method_name), code in methods.items():
        exec(code, namespace)
        method = namespace.pop(method_name)
        method.__qualname__ = f"{class_name}.{method_name}"
        setattr(getattr(httptools_impl, class_name), method_name, method)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated", action="store_true", required=True)
    parser.add_argument("--app-main-sha256", required=True)
    parser.add_argument("--protocol-sha256", required=True)
    parser.add_argument("--control", choices=CONTROLS)
    args = parser.parse_args()
    if not all(DIGEST.fullmatch(value) for value in (args.app_main_sha256, args.protocol_sha256)):
        parser.error("source checks require lowercase SHA-256 digests")

    import uvicorn

    probe = ProtocolProbe(args.control)
    install_protocol(probe, args.protocol_sha256)
    probe.app = asgi.load_api(probe, args.app_main_sha256)
    try:
        uvicorn.run(probe, host="0.0.0.0", port=8000, interface="asgi3", workers=1)
    finally:
        probe.flush()


if __name__ == "__main__":
    main()
