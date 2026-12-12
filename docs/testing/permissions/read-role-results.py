"""只在服务器读取一版已结束的后台检查。只输出路径模板和账号类别。"""
import hashlib
import json
from pathlib import Path
import re
import sys


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(job):
    if not re.fullmatch(r'[a-z0-9-]+', job):
        raise ValueError('请指定本机检查目录的名称')
    folder = Path('/opt/hrms-release-backups') / job
    if folder.resolve() != folder or not sys.platform.startswith('linux'):
        raise ValueError('仅在测试服务器读取原件')
    source = folder / 'source-manifest.json'
    fingerprint = digest(source)
    manifest = json.loads(source.read_bytes())
    assert fingerprint == (folder / 'manifest.sha256').read_text().strip()
    revision = manifest['revision']
    assert re.fullmatch('[0-9a-f]{40}', revision) and revision[:8] in job
    if job.startswith('combined-'):
        folder = folder / 'candidate-attempt'
        log, report = folder / 'api-full.log', folder / 'api-tests.json'
        scope = 'full_api'
    else:
        assert (folder / 'runner.exit').read_text().strip() == '0'
        assert (folder / 'api-targeted.exit').read_text().strip() == '0'
        log, report = folder / 'api-targeted.log', folder / 'api-targeted-verification.json'
        scope = 'targeted'
    result = json.loads(report.read_bytes())
    audit = json.loads((folder / 'api-audit.json').read_bytes())
    assert result['status'] == audit['status'] == 'PASS'
    assert audit['source_manifest_sha256'] == fingerprint
    assert result['image'] == audit['image'] and result['temporary_resources_cleaned']
    if scope == 'targeted':
        assert result['log_sha256'] == digest(log) and result['source_revision'] == revision
        assert result['candidate'] == job and result['source_fingerprints_checked_before_and_after']
    else:
        assert result['source_manifest_sha256'] == fingerprint
    modes = ['development', 'production']
    assert result['modes'] == modes
    text = log.read_text(errors='replace')
    parts = re.split('^运行模式：([a-z]+)\\s*$', text, flags=re.M)
    assert parts[1::2] == modes
    entries = {}
    for mode, section, expected in zip(modes, parts[2::2], result['tests_each_mode'], strict=True):
        assert re.findall('^=*[ ]*([0-9]+) passed(?:, [0-9]+ warnings?)? in ', section, re.M) == [str(expected)]
        counts = re.findall('^ROLE_OPERATION_COUNT ([0-9]+)$', section, re.M)
        rows = {}
        for raw in re.findall('^ROLE_OPERATION (.+)$', section, re.M):
            row = json.loads(raw)
            assert row['method'] in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
            assert re.fullmatch(r'/api/v1/[a-zA-Z0-9_/{}.:-]+', row['path'])
            key = row['method'] + ' ' + row['path']
            assert key not in rows
            rows[key] = []
            for actor, status in row['outcomes']:
                assert actor in ('role', 'super', 'unconfirmed')
                assert status in ('accepted', 'forbidden', 'unauthenticated', 'conflict', 'not_found')
                rows[key].append(actor + ' ' + status)
        assert counts == [str(len(rows))] and rows
        entries[mode] = rows
    first, second = entries.values()
    assert first.keys() == second.keys()
    summary = {}
    for mode, rows in entries.items():
        allowed = {path for path, statuses in rows.items() if 'role accepted' in statuses}
        denied = {path for path, statuses in rows.items() if 'role forbidden' in statuses}
        summary[mode] = dict(accepted=len(allowed), forbidden=len(denied), both=len(allowed & denied),
                             missing_success=len(rows)-len(allowed), unobserved=sum(not v for v in rows.values()))
    return dict(revision=revision, source_manifest_sha256=fingerprint, scope=scope, job=job,
                log_sha256=digest(log), report_sha256=digest(report), tests_each_mode=result['tests_each_mode'],
                all_permissions_accepted=False, both_modes_identical=first == second, summary=summary,
                entries=len(first), **entries)


if __name__ == '__main__':
    print(json.dumps(read(sys.argv[1]), separators=(',', ':')))
