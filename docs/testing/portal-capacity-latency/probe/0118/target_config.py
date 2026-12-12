"""从指定的静态清单和整套检查回执生成不可自动切换的受测版本。"""
import hashlib
import json
from pathlib import PurePosixPath
import re


MIGRATION = "0118_scheme_daily_hours"
CANDIDATE_API_TEST_MEMORY = "2g"
IMAGE_KEYS = ("api", "web", "tested_web_builder")
REQUIRED_SOURCE = (
    "apps/api/alembic/versions/0105_payroll_day_count.py",
    "apps/api/alembic/versions/0106_payroll_month_start.py",
    "apps/api/alembic/versions/0107_sick_leave_pay.py",
    "apps/api/alembic/versions/0108_payroll_reopen_revision.py",
    "apps/api/alembic/versions/0109_sick_leave_payroll_review.py",
    "apps/api/alembic/versions/0110_payroll_reopen_request.py",
    "apps/api/alembic/versions/0111_payroll_reopen_trial.py",
    "apps/api/alembic/versions/0112_payroll_detail_revision.py",
    "apps/api/alembic/versions/0113_payroll_tax_generation.py",
    "apps/api/alembic/versions/0114_payroll_relock.py",
    "apps/api/alembic/versions/0115_preserve_tax_history.py",
    "apps/api/alembic/versions/0116_declaration_exports.py",
    "apps/api/alembic/versions/0117_prior_plan_reviews.py",
    f"apps/api/alembic/versions/{MIGRATION}.py",
    "apps/api/app/api/auth.py",
    "apps/api/app/api/deps.py",
    "apps/api/app/api/employee.py",
    "apps/api/app/api/payroll.py",
    "apps/api/app/core/db.py",
    "apps/api/app/core/logging.py",
    "apps/api/app/main.py",
    "apps/api/app/models/approval.py",
    "apps/api/app/models/attendance.py",
    "apps/api/app/models/payroll.py",
    "apps/api/app/models/system.py",
    "apps/api/app/services/payroll_day_count.py",
    "apps/api/app/services/personnel_effect_clock.py",
    "apps/api/constraints.txt",
    "apps/api/requirements.txt",
    "apps/web/src/api/payroll.ts",
    "apps/web/src/pages/PayrollPage.tsx",
    "infra/docker-compose.yml",
    "infra/docker/api.Dockerfile",
    "infra/docker/web-tested.Dockerfile",
    "infra/docker/web.Dockerfile",
    "infra/nginx/hrms.conf",
    "infra/nginx/web.conf",
    "infra/scripts/audit-image.py",
    "infra/scripts/check-candidate.py",
    "infra/scripts/run-tests.sh",
)
LOCK_NAME = "target-lock.json"
RUNTIME_FILES = ("drive.py", "fixture.py", "run-baseline.py", "summarize.py", "target_config.py")


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 含重复字段")
    return result


def read_artifact(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"缺少普通文件 {path.name}")
    raw = path.read_bytes()
    value = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 应为 JSON 对象")
    return value, hashlib.sha256(raw).hexdigest()


def validate_lock(target):
    if (set(target) != {"format", "migration", "revision", "candidate_tag", "source_manifest_sha256",
                        "source_files", "critical_sources", "candidate_run_sha256", "images"}
            or type(target["format"]) is not int or target["format"] != 1 or target["migration"] != MIGRATION):
        raise ValueError("受测版本锁格式或迁移版本不符合本模板")
    if not (matches(r"[0-9a-f]{40}", target["revision"])
            and matches(r"[a-z0-9][a-z0-9-]{0,79}", target["candidate_tag"])
            and matches(r"[0-9a-f]{64}", target["source_manifest_sha256"])
            and matches(r"[0-9a-f]{64}", target["candidate_run_sha256"])
            and type(target["source_files"]) is int and target["source_files"] >= len(REQUIRED_SOURCE)):
        raise ValueError("受测版本、批次目录或清单摘要无效")
    source = target["critical_sources"]
    if (not isinstance(source, dict) or set(source) != set(REQUIRED_SOURCE)
            or not all(matches(r"[0-9a-f]{64}", digest) for digest in source.values())):
        raise ValueError("缺少运行所需的源码指纹")
    images = target["images"]
    if (not isinstance(images, dict) or set(images) != set(IMAGE_KEYS)
            or not all(matches(r"sha256:[0-9a-f]{64}", image) for image in images.values())):
        raise ValueError("整套检查回执须包含完整镜像 ID")
    return target


def lock_from_evidence(manifest_path, candidate_path):
    manifest, manifest_sha = read_artifact(manifest_path)
    candidate, candidate_sha = read_artifact(candidate_path)
    source = manifest.get("files")
    if not isinstance(source, dict) or not set(REQUIRED_SOURCE) <= source.keys():
        raise ValueError("冻结清单缺少 0118 迁移或必要的入口、日志和检查文件")
    for name, digest in source.items():
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or path.as_posix() != name
                or not matches(r"[0-9a-f]{64}", digest)):
            raise ValueError("冻结清单含无效路径或文件指纹")
    revision = manifest.get("revision")
    if (candidate.get("status") != "PASS" or candidate.get("temporary_resources_cleaned") is not True
            or candidate.get("automatic_activation") is not False
            or candidate.get("revision") != revision or candidate.get("source_manifest_sha256") != manifest_sha
            or candidate.get("api_test_memory") != CANDIDATE_API_TEST_MEMORY):
        raise ValueError("整套检查未收尾，或回执与指定冻结清单、内存档位不一致")
    images = candidate.get("images")
    if not isinstance(images, dict):
        raise ValueError("回执缺少镜像")
    return validate_lock({
        "format": 1, "migration": MIGRATION, "revision": revision,
        "candidate_tag": candidate.get("tag"), "source_manifest_sha256": manifest_sha, "source_files": len(source),
        "critical_sources": {name: source[name] for name in REQUIRED_SOURCE},
        "candidate_run_sha256": candidate_sha, "images": {key: images.get(key) for key in IMAGE_KEYS},
    })
