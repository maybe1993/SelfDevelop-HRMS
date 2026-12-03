"""复用 0085 的已验证镜像，使用独立临时容器执行一次完整工资试算。"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


BASE = Path('/opt/hrms-release-backups/punch-files-0ae7132d-api-r4')
REVISION = '0ae7132d53e1a4b2fa6c24fbb280194743118c50'
OUT = Path(__file__).resolve().parent
SOURCE = BASE / 'source'
API_CPUS = '0.75'
DATABASE_CPUS = '0.5'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_sources(manifest, fixture, fixture_hash):
    assert digest(fixture) == fixture_hash
    for name, expected in manifest['files'].items():
        path = (SOURCE / name).resolve()
        assert path.is_relative_to(SOURCE) and digest(path) == expected, name


def available_memory():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) * 1024
    raise RuntimeError('无法读取主机可用内存')


def volume_bytes(run_key):
    result = subprocess.run(['docker', 'exec', f'{run_key}-pg', 'df', '-k', '/var/lib/postgresql/data'],
                            capture_output=True, text=True)
    if result.returncode == 0:
        return int(result.stdout.splitlines()[-1].split()[2]) * 1024
    return None


def execute(count, fixture_hash, sample):
    fixture = OUT / 'check/scale_server.py'
    assert OUT.parent == BASE.parent and re.fullmatch(r'payroll-scale-dec03-(?:pilot|full|calendar)-r[0-9]+', OUT.name)
    assert sample in ('calendar', 'sparse')
    api_memory, database_memory, database_tmpfs = ('1536m', '1792m', '1024m') if sample == 'calendar' else (
        '896m', '1152m', '512m')
    fixture.parent.chmod(0o755)
    fixture.chmod(0o644)
    run_key = 'hrms-check-' + OUT.name
    manifest_path = BASE / 'source-manifest.json'
    manifest = json.loads(manifest_path.read_text())
    audit = json.loads((BASE / 'api-audit.json').read_text())
    targeted = json.loads((BASE / 'api-targeted-verification.json').read_text())
    image = audit['image']
    assert manifest['revision'] == targeted['source_revision'] == REVISION
    assert audit['status'] == targeted['status'] == 'PASS' and targeted['image'] == image
    assert audit['source_manifest_sha256'] == digest(manifest_path)
    assert subprocess.check_output(['docker', 'image', 'inspect', image, '--format', '{{.Id}}'], text=True).strip() == image
    disk_before = shutil.disk_usage(OUT).free
    assert disk_before >= 2 * 1024**3, '主机磁盘可用空间低于 2 GiB，未创建本次作业容器'
    memory_before = available_memory()
    if sample == 'calendar':
        assert memory_before >= 5 * 1024**3, '主机当前可用内存不足以运行隔离的全月样本'
    verify_sources(manifest, fixture, fixture_hash)

    script = (SOURCE / 'infra/scripts/run-tests.sh').read_text()
    replacements = {
        '-v "$DEPLOY_DIR/apps/api/tests:/app/tests:ro"':
            f'-v "$DEPLOY_DIR/apps/api/tests:/app/tests:ro" -v "{fixture.parent}:/app/extra:ro"',
        'nosuid,size=256m': f'nosuid,size={database_tmpfs}',
        '--cpus 0.5 --memory 512m': f'--cpus {DATABASE_CPUS} --memory {database_memory}',
        'for mode in development production; do': 'for mode in production; do',
        'modes=["development","production"]': 'modes=["production"]',
        'run_api pytest /app/tests -q -p no:cacheprovider':
            f'run_api env PAYROLL_SCALE_DISPOSABLE=1 PAYROLL_SCALE_COUNT={count} PAYROLL_SCALE_SAMPLE={sample} '
            'python -m pytest /app/extra/scale_server.py -qs -p no:cacheprovider',
    }
    for old, new in replacements.items():
        assert script.count(old) == 1, old
        script = script.replace(old, new)
    path = OUT / 'suite.sh'
    path.write_text(script)
    log = OUT / 'private.log'
    environment = dict(os.environ, DEPLOY_DIR=str(SOURCE), API_IMAGE=image, TEST_RUN_KEY=run_key,
                       API_TEST_CPUS=API_CPUS, API_TEST_MEMORY=api_memory, TEST_REPORT=str(OUT / 'probes.json'))
    memory_floor = memory_before
    measured_volume_max = 0
    with log.open('x') as stdout:
        with subprocess.Popen(['nice', '-n', '12', 'bash', str(path)], env=environment, stdout=stdout,
                              stderr=subprocess.STDOUT) as run:
            while True:
                try:
                    run_status = run.wait(timeout=20)
                    break
                except subprocess.TimeoutExpired:
                    memory_floor = min(memory_floor, available_memory())
                    measured_volume_max = max(measured_volume_max, volume_bytes(run_key) or 0)
    verify_sources(manifest, fixture, fixture_hash)
    label = f'label=io.hrms.check-run={run_key}'
    containers = subprocess.check_output(['docker', 'ps', '-aq', '--filter', label], text=True).strip()
    networks = subprocess.check_output(['docker', 'network', 'ls', '-q', '--filter', label], text=True).strip()
    cleaned = not containers and not networks
    stages = [json.loads(line.partition('PAYROLL_SCALE ')[2]) for line in log.read_text(errors='replace').splitlines()
              if line.startswith('PAYROLL_SCALE ')]
    verified = next((stage for stage in stages if stage['stage'] == 'verified_payroll'), None)
    success = run_status == 0 and cleaned and verified is not None
    limit = ('PASS' if verified['payroll_under_300_seconds'] else 'FAIL') if success and count == 5000 else 'NOT_EVALUATED'
    report = dict(status='PASS' if success else 'NEEDS_REVIEW', scale_threshold=limit, target_seconds=300,
                  scope='authenticated ASGI requests in an isolated production-configured container',
                  sample=('all employees have all 31 scheduled days' if sample == 'calendar' else
                          'two full-month employees; remaining employees hired on the last day'),
                  expected_employees=count, source_revision=REVISION, source_files_checked=len(manifest['files']),
                  image=image, fixture_sha256=fixture_hash, runner_sha256=digest(Path(__file__)),
                  cpu_limits=dict(api=API_CPUS, postgres=DATABASE_CPUS, redis='0.25'),
                  memory_limits=dict(api=api_memory, postgres=database_memory, postgres_tmpfs=database_tmpfs, redis='128m'),
                  host_available_memory_bytes=dict(before=memory_before, sampled_minimum=memory_floor, after=available_memory()),
                  postgres_tmpfs_largest_20s_sample_bytes=measured_volume_max,
                  disk_free_before=disk_before, disk_free_after=shutil.disk_usage(OUT).free, stages=stages,
                  probes_completed=(OUT / 'probes.json').is_file(), runner_exit=run_status,
                  temporary_resources_cleaned=cleaned, private_log_sha256=digest(log),
                  checked_at_utc=datetime.now(timezone.utc).isoformat())
    with (OUT / 'result.json').open('x') as stream:
        json.dump(report, stream, indent=2)
    return 0 if success else 1


if __name__ == '__main__':
    os.umask(0o077)
    employee_count = int(sys.argv[1])
    assert employee_count in (10, 5000)
    raise SystemExit(execute(employee_count, sys.argv[2], sys.argv[3]))
