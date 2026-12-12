"""只在服务器读已有专项原件。整套格式及损坏样本只在内存构造，不会生成整套通过记录。"""
import hashlib
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

base = Path(__file__).resolve().parent
read = runpy.run_path(str(base / "read-role-results.py"))["read"]
compare = runpy.run_path(str(base / "compare-role-results.py"))["summarize"]
job, fingerprint = sys.argv[1:3]
result = compare(read(job, fingerprint))
assert result["scope"] == "targeted"
assert result["all_permissions_accepted"] is False
source = Path("/opt/hrms-release-backups") / job
samples = {f: (source / f).read_bytes() for f in ("source-manifest.json", "manifest.sha256", "api-audit.json")}
samples["api-full.log"] = (source / "api-targeted.log").read_bytes()
samples["api-tests.json"] = json.dumps(dict(status="PASS", image=result["image"],
    temporary_resources_cleaned=True, modes=["development", "production"], tests_each_mode=result["tests_each_mode"],
    source_manifest_sha256=fingerprint, application_probes=True, payroll_basis=True)).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def receipt(data):
    return json.dumps(dict(status="PASS", temporary_resources_cleaned=True, finished_at_utc="synthetic",
        revision=result["revision"], source_manifest_sha256=fingerprint, images={"api": result["image"]},
        log_sha256={"api-full.log": sha(data["api-full.log"])},
        report_sha256={k: sha(data[k]) for k in ("api-tests.json", "api-audit.json")})).encode()


def simulated(data):
    with patch.dict(read.__globals__, {"original": lambda path: data[path.name]}):
        return compare(read("combined-" + result["revision"][:8] + "-synthetic-memory-only", fingerprint))


samples["candidate-run.json"] = receipt(samples)
assert simulated(samples)["groups"] == result["groups"]
checks = {}
for key in ("api-audit.json", "api-tests.json", "api-full.log", "one_mode", "duplicate", "failed", "no_roles", "running"):
    data = samples.copy()
    if key in data:
        data[key] += b" "
    elif key == "running":
        data["candidate-run.json"] = b'{"status":"RUNNING"}'
    else:
        log = data["api-full.log"].decode()
        if key == "one_mode":
            log = log.split("运行模式：production")[0]
        elif key == "duplicate":
            log += "\n" + next(line for line in log.splitlines() if line.startswith("ROLE_OPERATION ")) + "\n"
        elif key == "failed":
            log = log.replace(" passed in ", " failed in ", 1)
        elif key == "no_roles":
            log = "\n".join(x for x in log.splitlines() if not x.startswith("ROLE_OPERATION"))
        data["api-full.log"] = log.encode()
        data["candidate-run.json"] = receipt(data)
    try:
        simulated(data)
    except ValueError as exc:
        checks[key] = str(exc)
    else:
        raise AssertionError("未识别检查材料变化 " + key)
print(json.dumps(dict(job=job, revision=result["revision"], source_manifest_sha256=fingerprint,
    scripts={p.name: sha(p.read_bytes()) for p in [Path(__file__), base / "read-role-results.py",
    base / "compare-role-results.py"]}, targeted_summary=result["combined"], tests_each_mode=result["tests_each_mode"],
    simulated_full_format_only=True, rejected=checks), ensure_ascii=False))
