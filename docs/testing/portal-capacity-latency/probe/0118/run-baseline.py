"""用锁定的 0118 同版镜像及原入口配置测量员工本人申请分页。"""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys
import time

from summarize import summarize
from target_config import (
    CANDIDATE_API_TEST_MEMORY, LOCK_NAME, MIGRATION, RUNTIME_FILES, read_artifact, validate_lock,
)


OUT = Path(__file__).resolve().parent
ROOT = Path("/opt/hrms-release-backups")
API_CMD = ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
DEPENDENCY_REFS = {
    "pg": "postgres:16-alpine@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea",
    "redis": "redis:7-alpine@sha256:858f009f9709ce576febc734aa78b8f6d624b82571f9ddb6bda4377c833b3499",
    "nginx": "nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10",
}
CPU = {"pg": "1.00", "redis": "0.10", "api": "1.50", "web": "0.05", "proxy-b": "0.50", "driver": "0.50"}
MEMORY = {"pg": "850m", "redis": "128m", "api": "768m", "web": "128m", "proxy-b": "128m", "driver": "512m"}
TABLES = ("employee", "department", "app_user", "user_role", "role", "permission", "role_permission",
          "flow_template", "flow_instance", "flow_template_version", "daily_attendance", "punch_record",
          "salary_scheme", "payroll_detail", "payslip_issue", "payroll_declaration_export", "payroll_annual_plan",
          "attendance_punch_tolerance",
          "attendance_punch_tolerance_employee", "alembic_version")
KEY = "hrms-check-" + OUT.name
LABEL = "io.hrms.uat02=" + KEY
NETWORK = KEY + "-net"
NAMES = {unit: KEY + "-" + unit for unit in CPU}
DOCKER = ("docker", "--host", "unix:///var/run/docker.sock")
LOG = None


def command(*args, stdout=subprocess.PIPE, timeout=70, cwd=None):
    return subprocess.run(args, stdout=stdout, stderr=LOG, check=True, timeout=timeout, cwd=cwd).stdout


def docker(*args, **kwargs):
    return command(*DOCKER, *args, **kwargs)


def status(*args, stdout=subprocess.PIPE, timeout=70):
    return subprocess.run(args, stdout=stdout, stderr=LOG, timeout=timeout).returncode


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(name, body):
    target = OUT / (name + ".json")
    pending = target.with_suffix(".json.pending")
    with pending.open("x") as stream:
        json.dump(body, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    pending.replace(target)


def phase(value):
    save("phase", {"phase": value, "at_utc": datetime.now(timezone.utc).isoformat()})


def secret_environment(name, values):
    path = OUT / (name + ".private.env")
    with path.open("x") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in values.items())
    return str(path)


def inspect(reference, kind="container"):
    return json.loads(docker(kind, "inspect", reference))[0]


def mount(source, target):
    return ("--mount", f"type=bind,src={OUT / source},dst={target},readonly")


def run_container(unit, image, *flags, args=()):
    docker("create", "--pull=never", "--name", NAMES[unit], "--label", LABEL, "--network", NETWORK,
           "--network-alias", unit, "--cpus", CPU[unit], "--cpu-shares", "64", "--memory", MEMORY[unit],
           "--pids-limit", "192", "--log-opt", "max-size=5m", "--log-opt", "max-file=2",
           *flags, image, *args)
    info = inspect(NAMES[unit])
    assert info["Config"]["Labels"]["io.hrms.uat02"] == KEY and info["Image"] == image
    assert not info["HostConfig"].get("PortBindings") and not info["HostConfig"]["PublishAllPorts"]
    assert info["HostConfig"]["NetworkMode"] == NETWORK
    assert set(info["NetworkSettings"]["Networks"]) in (set(), {NETWORK})
    docker("start", NAMES[unit])


def wait_until(check, description):
    for _ in range(45):
        try:
            if check():
                return
        except (subprocess.SubprocessError, ValueError, KeyError):
            pass
        time.sleep(1)
    raise TimeoutError(description)


def psql(sql):
    return docker("exec", NAMES["pg"], "sh", "-ec",
                  'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -c "$1"',
                  "psql", "BEGIN READ ONLY; " + sql + "; COMMIT;", timeout=15).decode().strip()


def snapshot():
    parts = []
    for table in TABLES:
        parts.append(f"SELECT '{table}', count(*)::text, "
                     f"md5(coalesce(string_agg(to_jsonb(t)::text, chr(10) ORDER BY to_jsonb(t)::text), '')) FROM {table} t")
    account = "to_jsonb(t) - 'last_login_at'"
    parts.append("SELECT 'app_user_without_last_login_at', count(*)::text, "
                 f"md5(coalesce(string_agg(({account})::text, chr(10) ORDER BY ({account})::text), '')) FROM app_user t")
    result = {}
    for row in psql(" UNION ALL ".join(parts)).splitlines():
        table, count, fingerprint = row.split("|")
        assert table not in result and re.fullmatch(r"[0-9a-f]{32}", fingerprint)
        result[table] = {"count": int(count), "row_fingerprint": fingerprint}
    assert result.keys() == set(TABLES) | {"app_user_without_last_login_at"}
    return result


def read_sources(target, target_sha):
    state = ROOT / target["candidate_tag"]
    revision = target["revision"]
    source_sha = target["source_manifest_sha256"]
    assert state.resolve() == state and state.is_dir()
    manifest, manifest_sha = read_artifact(state / "source-manifest.json")
    assert manifest_sha == source_sha
    assert manifest["revision"] == revision and len(manifest["files"]) == target["source_files"]
    for name, value in target["critical_sources"].items():
        file = state / "source" / name
        assert file.resolve() == file and manifest["files"][name] == value and sha(file) == value, name
    compose = (state / "source/infra/docker-compose.yml").read_text()
    assert all(f"image: {reference}" in compose for reference in DEPENDENCY_REFS.values())

    assert (state / "runner.exit").read_text().strip() == "0", "整套检查未正常退出"
    candidate, candidate_sha = read_artifact(state / "candidate-run.json")
    assert candidate_sha == target["candidate_run_sha256"], "整套检查回执已变化"
    assert (candidate["status"] == "PASS" and candidate["temporary_resources_cleaned"] is True
            and candidate["revision"] == revision and candidate["source_manifest_sha256"] == source_sha
            and candidate["tag"] == state.name and candidate["automatic_activation"] is False)
    assert candidate["api_test_memory"] == CANDIDATE_API_TEST_MEMORY
    assert all(candidate["images"][kind] == image for kind, image in target["images"].items())
    images = {}
    for kind in ("api", "web"):
        image = target["images"][kind]
        for report_kind in ("audit", "tests"):
            filename = f"{kind}-{report_kind}.json"
            report, report_sha = read_artifact(state / filename)
            assert report_sha == candidate["report_sha256"][filename]
            assert report["status"] == "PASS" and report["image"] == image
            assert report["source_manifest_sha256"] == source_sha
            if report_kind == "audit":
                assert report["kind"] == kind and report["application_secret_names"] == []
            elif kind == "api":
                assert report["modes"] == ["development", "production"] and report["migration"] == "head"
                assert all(report[key] is True for key in ("application_probes", "payroll_basis", "temporary_resources_cleaned"))
                counts = report["tests_each_mode"]
                assert len(counts) == 2 and all(type(count) is int and count > 0 for count in counts)
            else:
                assert report["full_suite"] is True and report["artifacts_match"] is True and report["runtime_exit"] == 0
                assert report["unhandled_errors"] == 0 and report["runtime_nginx_probe"] is True
                assert report["tested_builder_image"] == target["images"]["tested_web_builder"]
        info = inspect(image, "image")
        labels = info["Config"]["Labels"]
        assert info["Id"] == image and labels["org.opencontainers.image.revision"] == revision
        assert labels["io.hrms.source-manifest-sha256"] == source_sha
        if kind == "api":
            assert info["Config"]["Cmd"] == API_CMD
            assert not info["Config"].get("Entrypoint") and info["Config"]["User"] == "app"
        images[kind] = image

    artifacts = state / "candidate-attempt/web-artifacts.json"
    assert artifacts.resolve() == artifacts
    tested, artifacts_sha = read_artifact(artifacts)
    assert artifacts_sha == candidate["web_artifact_manifest_sha256"]
    assert tested["runtime_image"] == images["web"] and tested["tested_builder"] == target["images"]["tested_web_builder"]
    assert "index.html" in tested["files"] and len(tested["files"]) > 1
    # Docker repository digests and local image IDs can differ. Resolve the pinned local refs without pulling.
    dependencies = {kind: inspect(reference, "image")["Id"] for kind, reference in DEPENDENCY_REFS.items()}
    assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in dependencies.values())
    assert candidate["infrastructure_images"] == {
        "postgres": dependencies["pg"], "redis": dependencies["redis"],
    }
    save("source-and-images", {"status": "PASS", "revision": revision, "source_manifest_sha256": source_sha,
                              "source_sha256": target["critical_sources"], "source_manifest_files": target["source_files"],
                              "candidate_api_test_memory": candidate["api_test_memory"],
                              "candidate_run_sha256": candidate_sha, "target_lock_sha256": target_sha,
                              "candidate_report_sha256": candidate["report_sha256"],
                              "images": images, "infrastructure_images": dependencies,
                              "infrastructure_references": DEPENDENCY_REFS})
    return images, tested["files"]["index.html"], dependencies


def resources():
    reading = {"host_cpu": Path("/proc/stat").read_text().splitlines()[0],
               "loadavg": os.getloadavg(), "cgroups": {}}
    for unit, name in NAMES.items():
        pid = inspect(name)["State"]["Pid"]
        assert pid > 0
        lines = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
        relative = next(line[3:] for line in lines if line.startswith("0::"))
        cgroup = Path("/sys/fs/cgroup") / relative.lstrip("/")
        reading["cgroups"][unit] = {
            metric: {key: int(value) for key, value in (line.split() for line in (cgroup / metric).read_text().splitlines())}
            for metric in ("cpu.stat", "memory.events")
        }
    return reading


def verify_isolation():
    network = inspect(NETWORK, "network")
    assert network["Internal"] and network["Labels"]["io.hrms.uat02"] == KEY
    containers = {unit: inspect(name) for unit, name in NAMES.items()}
    assert set(network["Containers"]) == {item["Id"] for item in containers.values()}
    identity = {}
    for unit, item in containers.items():
        config = item["HostConfig"]
        assert item["State"]["Running"] and not item["State"]["OOMKilled"]
        assert set(item["NetworkSettings"]["Networks"]) == {NETWORK}
        assert not config.get("PortBindings") and not config["PublishAllPorts"]
        assert item["Config"]["Labels"]["io.hrms.uat02"] == KEY
        identity[unit] = {"id": item["Id"], "image": item["Image"], "started_at": item["State"]["StartedAt"],
                          "nano_cpus": config["NanoCpus"], "memory_bytes": config["Memory"], "restart_count": item["RestartCount"]}
    return identity


def formal_container_identity():
    ids = set()
    for project in ("hrms", "hrms-company-0091"):
        ids.update(docker("ps", "--all", "--no-trunc", "--filter", f"label=com.docker.compose.project={project}",
                          "--format", "{{.ID}}").decode().split())
    if not ids:
        return []
    fields = ('{"name":{{json .Name}},"id":{{json .Id}},"image":{{json .Image}},'
              '"started_at":{{json .State.StartedAt}},"running":{{json .State.Running}}}')
    output = docker("container", "inspect", "--format", fields, *ids).decode().splitlines()
    return sorted((json.loads(line) for line in output), key=lambda item: item["name"])


def measure(stage, concurrency, subjects, rounds):
    directory = OUT / stage
    directory.mkdir()
    before = resources()
    started = datetime.now(timezone.utc).isoformat()
    with (directory / "client.jsonl").open("xb") as output:
        drive_exit = status(*DOCKER, "exec", NAMES["driver"], "python3", "/probe/drive.py",
                            f"/scenario/{stage}.private.json", "--order", ",".join(["b"] * rounds),
                            "--route", "requests", "--concurrency", str(concurrency), stdout=output, timeout=180)
    after = resources()
    # 补读一次状态。日志在客户端收完响应后采集，数据库读回独立于 API。
    after_db = snapshot()
    save(stage + "/resources", {"before": before, "after": after, "start_utc": started})
    save(stage + "/driver-exit", {"exit_code": drive_exit})
    logs = (("proxy-b", "nginx"), ("api", "api"))
    for unit, log in logs:
        with (directory / (log + ".private.log")).open("xb") as output:
            subprocess.run([*DOCKER, "logs", "--since", started, NAMES[unit]],
                           stdout=output, stderr=subprocess.STDOUT, check=True, timeout=30)
    result = summarize(directory, subjects=subjects, concurrency=concurrency, rounds=rounds, drive_exit=drive_exit)
    save(stage + "/correlated", result)
    return result, after_db


def run(concurrency, target, target_sha):
    phase("VERIFYING_FROZEN_IMAGES")
    images, web_index_sha, dependencies = read_sources(target, target_sha)
    formal_before = formal_container_identity()
    save("formal-read-only-before", {"containers": formal_before})
    phase("PREPARING_ISOLATED_DATABASE")
    pg_pass, redis_pass = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    pg_env = secret_environment("pg", {"POSTGRES_USER": "uat02", "POSTGRES_DB": "uat02", "POSTGRES_PASSWORD": pg_pass,
                                       "TZ": "Asia/Shanghai", "PGTZ": "Asia/Shanghai"})
    redis_env = secret_environment("redis", {"REDIS_PASSWORD": redis_pass, "TZ": "Asia/Shanghai"})
    api_values = {
        "APP_ENV": "production", "DEBUG": "false", "COOKIE_SECURE": "false", "TZ": "Asia/Shanghai",
        "CORS_ORIGINS": '["http://proxy-b"]', "REDIS_URL": f"redis://:{redis_pass}@redis:6379/0",
        "DATABASE_URL": f"postgresql+asyncpg://uat02:{pg_pass}@pg:5432/uat02",
        "SECRET_KEY": secrets.token_urlsafe(40), "CSRF_SECRET": secrets.token_urlsafe(40),
    }
    api_env = secret_environment("api", api_values)
    fixture_env = secret_environment("fixture", dict(api_values, UAT_SECRET_SEED=secrets.token_urlsafe(32) + "_8t",
                                                     PYTHONPATH="/app"))
    docker("network", "create", "--internal", "--label", LABEL, NETWORK)
    assert inspect(NETWORK, "network")["Internal"]
    run_container("pg", dependencies["pg"], "--env-file", pg_env,
                  "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,size=256m",
                  args=("postgres", "-c", "max_connections=100", "-c", "shared_buffers=64MB", "-c", "timezone=Asia/Shanghai"))
    wait_until(lambda: docker("exec", NAMES["pg"], "sh", "-ec",
                              'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U "$POSTGRES_USER" '
                              '-d "$POSTGRES_DB" -Atqc "SELECT 1"', timeout=8).strip() == b"1", "postgres readiness")
    run_container("redis", dependencies["redis"], "--env-file", redis_env, "--tmpfs", "/data:rw,nosuid,size=64m",
                  args=("sh", "-ec", 'exec redis-server --maxmemory 64mb --appendonly no --requirepass "$REDIS_PASSWORD"'))
    temporary = ("run", "--rm", "--pull=never", "--network", NETWORK, "--label", LABEL, "--cpu-shares", "64",
                 "--cpus", "0.35", "--memory", "550m", "--pids-limit", "128", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp:rw,nosuid,size=64m")
    phase("MIGRATING_AND_SEEDING_200_EMPLOYEES")
    alembic = (*temporary, "--env-file", api_env, "--entrypoint", "alembic", images["api"])
    assert docker(*alembic, "heads", timeout=30).decode().split() == [MIGRATION, "(head)"]
    docker(*alembic, "upgrade", MIGRATION, timeout=180)
    assert psql("SELECT version_num FROM alembic_version") == MIGRATION
    docker(*temporary, "--env-file", fixture_env, *mount("fixture.py", "/app/uat02_fixture.py"),
           "--entrypoint", "python3", images["api"], "/app/uat02_fixture.py", "seed", timeout=250)
    seeded = snapshot()
    assert seeded["employee"]["count"] == seeded["app_user"]["count"] == 200
    assert seeded["flow_instance"]["count"] == 2400 and seeded["daily_attendance"]["count"] == 4000
    assert all(seeded[table]["count"] == 0 for table in ("punch_record", "payroll_detail", "payslip_issue",
                                                       "payroll_declaration_export", "payroll_annual_plan",
                                                       "attendance_punch_tolerance", "attendance_punch_tolerance_employee"))
    assert psql("SELECT count(*) FROM app_user WHERE last_login_at IS NOT NULL") == "0"
    save("synthetic-preparation", {"status": "PASS", "alembic_revision": MIGRATION, "fingerprints": seeded})

    # API、Web、入口都运行各自镜像的默认命令。入口只读挂载冻结配置。
    run_container("api", images["api"], "--env-file", api_env)
    run_container("web", images["web"])
    raw_config = ROOT / target["candidate_tag"] / "source/infra/nginx/hrms.conf"
    run_container("proxy-b", dependencies["nginx"], "--mount",
                  f"type=bind,src={raw_config},dst=/etc/nginx/conf.d/default.conf,readonly")
    wait_until(lambda: json.loads(docker("exec", NAMES["proxy-b"], "wget", "-qO-",
                                         "http://127.0.0.1/readyz", timeout=8))["checks"]
               == {"database": "ok", "redis": "ok"}, "isolated proxy readiness")
    config_sha = docker("exec", NAMES["proxy-b"], "sha256sum", "/etc/nginx/conf.d/default.conf").decode().split()[0]
    assert config_sha == target["critical_sources"]["infra/nginx/hrms.conf"]
    web_config_sha = docker("exec", NAMES["web"], "sha256sum", "/etc/nginx/conf.d/default.conf").decode().split()[0]
    assert web_config_sha == target["critical_sources"]["infra/nginx/web.conf"]
    home = docker("exec", NAMES["proxy-b"], "wget", "-qO-", "http://127.0.0.1/", timeout=8)
    assert hashlib.sha256(home).hexdigest() == web_index_sha
    api = inspect(NAMES["api"])
    assert api["Path"] == API_CMD[0] and api["Args"] == API_CMD[1:]
    docker("exec", NAMES["proxy-b"], "nginx", "-t")
    run_container("driver", images["api"], "--env-file", fixture_env, "--read-only",
                  "--tmpfs", "/tmp:rw,nosuid,size=64m", "--tmpfs", "/scenario:rw,nosuid,nodev,noexec,mode=1777,size=4m",
                  *mount("drive.py", "/probe/drive.py"), *mount("fixture.py", "/probe/fixture.py"),
                  "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--entrypoint", "sleep", args=("3600",))
    identity = verify_isolation()
    save("isolation", {"container_identity": identity, "entry_configuration_sha256": config_sha,
                       "api_command": API_CMD, "web_configuration_sha256": web_config_sha,
                       "web_index_sha256": web_index_sha, "host_ports_published": False})
    phase("LOGGING_IN_200_EMPLOYEES")
    login = json.loads(docker("exec", NAMES["driver"], "python3", "/probe/fixture.py", "matrix", timeout=650))
    assert login == {"login_codes": {"200": 200}, "synthetic_employees": 200,
                     "expected_requests_per_employee": 12, "expected_attendance_per_employee": 20}
    baseline = snapshot()
    assert psql("SELECT count(*) FROM app_user WHERE last_login_at IS NOT NULL") == "200"
    unchanged = all(seeded[table] == baseline[table] for table in seeded if table != "app_user")
    assert unchanged and seeded["app_user"] != baseline["app_user"]
    save("login-and-baseline", {"login": login, "last_login_at_recorded": 200,
                                "remaining_fields_unchanged": unchanged, "baseline": baseline})

    phase("MEASURING_TWO_EMPLOYEE_PILOT")
    pilot, after_pilot = measure("pilot", 1, 2, 1)
    save("pilot/database-readback", {"after": after_pilot, "matches_baseline": after_pilot == baseline})
    assert pilot["status"] == "PASS" and after_pilot == baseline and verify_isolation() == identity
    phase("MEASURING_" + str(concurrency) + "_EMPLOYEES")
    result, after_matrix = measure("matrix", concurrency, 200, 4)
    save("matrix/database-readback", {"before": after_pilot, "after": after_matrix,
                                      "matches_baseline": after_matrix == baseline})
    unchanged_runtime = verify_isolation() == identity
    stopped = {}
    for unit in ("proxy-b", "api"):
        assert inspect(NAMES[unit])["Config"]["Labels"]["io.hrms.uat02"] == KEY
        docker("stop", "--time", "15", NAMES[unit], timeout=25)
        state = inspect(NAMES[unit])["State"]
        stopped[unit] = {"exit_code": state["ExitCode"], "oom_killed": state["OOMKilled"], "running": state["Running"]}
    save("runtime-shutdown", {"unchanged_during_measurement": unchanged_runtime, "states": stopped})
    formal_after = formal_container_identity()
    save("formal-read-only-after", {"containers": formal_after, "same_as_before": formal_after == formal_before})
    passed = (result["status"] == "PASS" and after_matrix == baseline and unchanged_runtime
              and formal_after == formal_before
              and all(not item["oom_killed"] and not item["running"] and item["exit_code"] in (0, 143) for item in stopped.values()))
    return result.get("performance") if passed else None


def owned_resources(kind, *args):
    return docker(kind, *args, "--filter", f"label={LABEL}", "-q").decode().split()


def cleanup():
    errors = []
    for path in OUT.glob("*.private.env"):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            errors.append(path.name)

    try:
        for container in owned_resources("ps", "-a"):
            try:
                assert inspect(container)["Config"]["Labels"]["io.hrms.uat02"] == KEY
                docker("rm", "-fv", container, timeout=20)
            except Exception:
                errors.append(container)
    except (OSError, subprocess.SubprocessError):
        errors.append("CONTAINER_LIST_FAILED")
    try:
        for network in owned_resources("network", "ls"):
            try:
                config = inspect(network, "network")
                assert config["Labels"]["io.hrms.uat02"] == KEY and config["Name"] == NETWORK and not config["Containers"]
                docker("network", "rm", network, timeout=20)
            except Exception:
                errors.append(network)
    except (OSError, subprocess.SubprocessError):
        errors.append("NETWORK_LIST_FAILED")
    try:
        no_resources = not (owned_resources("ps", "-a") or owned_resources("network", "ls"))
    except (OSError, subprocess.SubprocessError):
        no_resources = False
        errors.append("RESOURCE_READBACK_FAILED")
    no_secrets = not list(OUT.glob("*.private.env"))
    clean = not errors and no_resources and no_secrets
    save("cleanup", {"status": "PASS" if clean else "NEEDS_REVIEW", "no_job_resources_left": no_resources,
                     "no_private_env_left": no_secrets, "protected_client_scenario_destroyed": no_resources, "errors": errors})
    return clean


def interrupted(signum, _frame):
    raise InterruptedError(f"signal {signum}")


def checked_target():
    checksum_path = OUT / "SHA256SUMS"
    assert checksum_path.is_file() and not checksum_path.is_symlink()
    entries = checksum_path.read_text().splitlines()
    expected = set(RUNTIME_FILES) | {LOCK_NAME}
    assert (len(entries) == len(expected) and all(re.fullmatch(r"[0-9a-f]{64}  [a-z0-9_.-]+", line) for line in entries)
            and {line.split("  ", 1)[1] for line in entries} == expected), "请先生成带版本锁的受测文件包"
    assert all((OUT / name).is_file() and not (OUT / name).is_symlink() for name in expected)
    command("sha256sum", "--strict", "-c", "SHA256SUMS", timeout=20, cwd=OUT)
    target, target_sha = read_artifact(OUT / LOCK_NAME)
    return validate_lock(target), target_sha


def main():
    global LOG
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-window", action="store_true", required=True)
    parser.add_argument("--concurrency", type=int, choices=(20, 200), required=True)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "linux" or os.cpu_count() != 4:
        parser.error("请在四核 Linux 服务器用未启用优化选项的 Python 运行")
    assert OUT.parent == ROOT and re.fullmatch(rf"uat02-[0-9a-f]{{8}}-baseline-c{args.concurrency}-r[1-9][0-9]*", OUT.name)
    assert OUT.stat().st_uid == os.getuid() and stat.S_IMODE(OUT.stat().st_mode) == 0o700
    os.umask(0o077)
    for variable in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        os.environ.pop(variable, None)

    fd = os.open("/tmp/hrms-candidate-check.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        assert os.fstat(lock.fileno()).st_uid == os.getuid()
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("已有作业占用共享锁，未启动并发测量") from None
        target, target_sha = checked_target()
        short_revision = target["revision"][:8]
        assert re.fullmatch(rf"uat02-{short_revision}-baseline-c{args.concurrency}-r[1-9][0-9]*", OUT.name)
        assert not (OUT / "operations.private.log").exists()
        if owned_resources("ps", "-a") or owned_resources("network", "ls"):
            raise SystemExit("本轮标签已有资源，先核对前次终态")
        for name in ("drive.py", "fixture.py"):
            (OUT / name).chmod(0o644)
        with (OUT / "operations.private.log").open("xb") as LOG:
            signal.signal(signal.SIGTERM, interrupted)
            signal.signal(signal.SIGINT, interrupted)
            result = None
            try:
                save("run-scope", {"candidate_revision": target["revision"], "target_lock_sha256": target_sha,
                                   "concurrency": args.concurrency,
                                   "subjects": 200, "waves": 4, "expected_reads": 800, "diagnostic_probes": False,
                                   "host_cpu_count": os.cpu_count(), "host_loadavg": os.getloadavg(),
                                   "cpu_caps": CPU, "memory_caps": MEMORY, "cpu_shares": 64})
                result = run(args.concurrency, target, target_sha)
            except (Exception, KeyboardInterrupt) as failure:
                traceback = failure.__traceback__
                while traceback.tb_next:
                    traceback = traceback.tb_next
                LOG.write(f"{type(failure).__name__} at {Path(traceback.tb_frame.f_code.co_filename).name}:{traceback.tb_lineno}\n".encode())
                LOG.flush()
            finally:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                signal.signal(signal.SIGINT, signal.SIG_IGN)
                try:
                    phase("CLEANING_UP")
                finally:
                    clean = cleanup()
                complete = result is not None and clean
                save("verdict", {"measurement": "PASS" if complete else "NEEDS_REVIEW",
                                 "performance": result if complete else {"status": "NOT_EVALUATED"},
                                 "cleanup": "PASS" if clean else "NEEDS_REVIEW"})
                phase("COMPLETE" if complete else "NEEDS_REVIEW")
        LOG = None
    return int(not complete)


if __name__ == "__main__":
    raise SystemExit(main())
