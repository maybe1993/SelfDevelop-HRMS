"""核对发布镜像；只输出去敏结论，不输出镜像运行密钥。"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

image_ref, manifest_file, kind = sys.argv[1:]
manifest_path = Path(manifest_file)
manifest = json.loads(manifest_path.read_text())
manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
def run(args):
    return subprocess.check_output(args, text=True)
metadata = json.loads(run(["docker", "image", "inspect", image_ref]))[0]
image = metadata["Id"]
labels = metadata["Config"].get("Labels") or {}
assert labels.get("io.hrms.source-manifest-sha256") == manifest_sha, "镜像与源码清单不一致"
assert labels.get("org.opencontainers.image.revision") == manifest["revision"], "来源提交标记不一致"
secret_names = []
for item in metadata["Config"].get("Env", []):
    name, value = item.split("=", 1)
    if value and (name in ("DATABASE_URL", "REDIS_URL", "ATTENDANCE_IMPORT_CLIENT_KEYS") or any(s in name.upper() for s in ("PASSWORD", "SECRET", "TOKEN", "API_KEY"))):
        secret_names.append(name)
assert not secret_names, "镜像保存了运行密钥，变量名称：" + str(secret_names)
expected = {}
if kind == "api":
    expected = {"/app/" + name[len("apps/api/"):]: digest for name, digest in manifest["files"].items()
                if name.startswith(("apps/api/app/", "apps/api/alembic/")) or name == "apps/api/alembic.ini"}
    code = """import pathlib,hashlib,json
expected=EXPECTED
actual={}
for name in expected:
    p=pathlib.Path(name)
    actual[name]=hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
bad=[str(p) for p in pathlib.Path('/app').rglob('*') if p.is_file() and (p.name.startswith('._') or p.name in ('.env','.DS_Store') or p.name.endswith('.local.md'))]
print(json.dumps(dict(files=actual,bad_files=bad)))
""".replace("EXPECTED", repr(expected))
    checked = json.loads(run(["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--entrypoint", "python", image, "-c", code]))
    assert checked["files"] == expected, "镜像中的代码与源码清单不一致"
    assert not checked["bad_files"], "镜像含不应发布的文件"
else:
    command = r"find /usr/share/nginx/html -type f \( -name '.env' -o -name '._*' -o -name '*.local.md' -o -name '.DS_Store' \)"
    bad = run(["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--entrypoint", "sh", image, "-c", command]).strip()
    assert not bad, "前端镜像含不应发布的文件"
print(json.dumps(dict(status="PASS", image=image, kind=kind, source_manifest_sha256=manifest_sha,
                      source_files_checked=len(expected), application_secret_names=secret_names), ensure_ascii=False))
