"""只在服务器读取一版已结束的后台检查。只输出路径模板和账号类别。"""
import hashlib
import json
from pathlib import Path
import re
import sys

MODES = ['development', 'production']
METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE'}
ACTORS = {'role', 'super', 'unconfirmed'}
OUTCOMES = {'accepted', 'forbidden', 'unauthenticated', 'conflict', 'not_found'}
PYTEST_DURATION = r' in [\d.]+s(?: \([\d:]+\))?'
PYTEST_RESULT = re.compile(r'(?:[0-9]+ [a-z]+(?:, [0-9]+ [a-z]+)*|no tests ran)' + PYTEST_DURATION)
PYTEST_PASS = re.compile(r'([0-9]+) passed(?:, [0-9]+ warnings?)?' + PYTEST_DURATION)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def original(path):
    require(path.is_file() and path.resolve() == path, f'缺少原始文件或文件指向其他位置：{path.name}')
    return path.read_bytes()


def digest(contents):
    return hashlib.sha256(contents).hexdigest()


def read_object(contents, name):
    try:
        value = json.loads(contents)
    except ValueError:
        raise ValueError(f'{name} 的 JSON 格式无效') from None
    require(isinstance(value, dict), f'{name} 缺少有效记录')
    return value


def read_mode(section, mode, expected):
    lines = section.splitlines()
    summaries = [line.strip('= \t') for line in lines if PYTEST_RESULT.fullmatch(line.strip('= \t'))]
    terminal = PYTEST_PASS.fullmatch(summaries[0]) if len(summaries) == 1 else None
    require(terminal is not None and int(terminal[1]) == expected,
            f'{mode} 缺少唯一的通过终态，或通过数量与原报告不同')

    rows = {}
    counts = []
    for line in lines:
        if line.startswith('ROLE_OPERATION_COUNT '):
            counts.append(line.removeprefix('ROLE_OPERATION_COUNT '))
        elif line.startswith('ROLE_OPERATION '):
            row = read_object(line.removeprefix('ROLE_OPERATION '), f'{mode} 操作记录')
            method, path = row.get('method'), row.get('path')
            require(isinstance(method, str) and method in METHODS
                    and isinstance(path, str) and re.fullmatch(r'/api/v1/[a-zA-Z0-9_/{}.:-]+', path),
                    f'{mode} 的操作方法或路径模板无效')
            key = method + ' ' + path
            require(key not in rows, f'{mode} 有重复的操作记录')
            outcomes = row.get('outcomes')
            require(isinstance(outcomes, list), f'{mode} 的操作缺少结果清单')
            outcomes_seen = set()
            for pair in outcomes:
                require(isinstance(pair, list) and len(pair) == 2 and all(isinstance(value, str) for value in pair)
                        and pair[0] in ACTORS and pair[1] in OUTCOMES, f'{mode} 的账号或结果分类无效')
                outcome = ' '.join(pair)
                require(outcome not in outcomes_seen, f'{mode} 有重复的账号与结果分类')
                outcomes_seen.add(outcome)
            rows[key] = sorted(outcomes_seen)
    require(rows and counts == [str(len(rows))], f'{mode} 缺少角色汇总，或操作数量与原记录不符')
    return rows


def read(job, expected_manifest_sha256=None):
    require(re.fullmatch(r'[a-z0-9-]+', job), '请指定本机检查目录的名称')
    folder = Path('/opt/hrms-release-backups') / job
    require(sys.platform.startswith('linux') and folder.resolve() == folder, '仅在测试服务器读取原件')
    source = original(folder / 'source-manifest.json')
    fingerprint = digest(source)
    manifest = read_object(source, '源码清单')
    require(fingerprint == original(folder / 'manifest.sha256').decode('ascii').strip(), '源码清单指纹不同')
    if expected_manifest_sha256 is not None:
        require(fingerprint == expected_manifest_sha256, '受测版本和指定版本不同，请先核对清单')
    revision = manifest.get('revision')
    require(isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}', revision) and revision[:8] in job,
            '检查目录与源码提交不符')

    if job.startswith('combined-'):
        scope = 'full_api'
        receipt_bytes = original(folder / 'candidate-run.json')
        receipt = read_object(receipt_bytes, '整套检查终态')
        require(receipt.get('status') == 'PASS' and receipt.get('temporary_resources_cleaned') is True
                and isinstance(receipt.get('finished_at_utc'), str) and receipt['finished_at_utc'].strip()
                and not receipt.get('failed_stage') and not receipt.get('interrupt_signal')
                and not receipt.get('unreaped_child_pid'), '整套检查未正常通过并完成清理')
        require(receipt.get('revision') == revision and receipt.get('source_manifest_sha256') == fingerprint,
                '整套检查终态与源码清单不符')
        exit_file = folder / 'runner.exit'
        if exit_file.exists() or exit_file.is_symlink():
            require(original(exit_file).strip() == b'0', '整套检查执行器退出异常')
        log_path = folder / 'candidate-attempt' / 'api-full.log'
        report_path = folder / 'api-tests.json'
        audit_path = folder / 'api-audit.json'
    else:
        scope = 'targeted'
        for name in ('runner.exit', 'api-targeted.exit'):
            require(original(folder / name).strip() == b'0', f'专项检查退出异常：{name}')
        log_path = folder / 'api-targeted.log'
        report_path = folder / 'api-targeted-verification.json'
        audit_path = folder / 'api-audit.json'

    log_bytes, report_bytes, audit_bytes = original(log_path), original(report_path), original(audit_path)
    log_sha, report_sha, audit_sha = digest(log_bytes), digest(report_bytes), digest(audit_bytes)
    result = read_object(report_bytes, '后台检查报告')
    audit = read_object(audit_bytes, '后台镜像核对报告')
    image = result.get('image')
    require(result.get('status') == audit.get('status') == 'PASS'
            and result.get('temporary_resources_cleaned') is True, '后台检查或清理未完整通过')
    require(audit.get('source_manifest_sha256') == fingerprint and isinstance(image, str)
            and re.fullmatch(r'sha256:[0-9a-f]{64}', image) and audit.get('image') == image,
            '后台报告的来源或镜像不一致')
    if scope == 'targeted':
        require(result.get('candidate') == job and result.get('source_revision') == revision
                and result.get('source_fingerprints_checked_before_and_after') is True
                and result.get('source_manifest_sha256', fingerprint) == fingerprint, '专项报告的受测来源不符')
        require(result.get('log_sha256') == log_sha, '专项原日志指纹与报告不符')
    else:
        images, log_hashes, report_hashes = (receipt.get(key) for key in ('images', 'log_sha256', 'report_sha256'))
        require(isinstance(images, dict) and images.get('api') == image
                and result.get('source_manifest_sha256') == fingerprint
                and not result.get('not_full_regression'), '后台报告与整套检查的镜像或来源不符')
        require(isinstance(log_hashes, dict) and log_hashes.get(log_path.name) == log_sha,
                '整套原日志指纹与终态记录不符')
        require(isinstance(report_hashes, dict) and report_hashes.get(report_path.name) == report_sha
                and report_hashes.get(audit_path.name) == audit_sha, '整套后台报告指纹与终态记录不符')

    tests = result.get('tests_each_mode')
    require(result.get('modes') == MODES and isinstance(tests, list) and len(tests) == len(MODES)
            and all(type(count) is int and count > 0 for count in tests), '报告缺少两种设置的通过数量')
    parts = re.split(r'^运行模式：[ \t]*(\S+)[ \t]*\r?$', log_bytes.decode('utf-8', errors='replace'), flags=re.M)
    require(parts[1::2] == MODES, '原日志缺少两种设置，或设置顺序不符')
    entries = {}
    for mode, section, expected in zip(MODES, parts[2::2], tests, strict=True):
        entries[mode] = read_mode(section, mode, expected)
    first, second = entries.values()
    require(first.keys() == second.keys(), '两种设置的操作清单不同')
    summary = {}
    for mode, rows in entries.items():
        allowed = {path for path, statuses in rows.items() if 'role accepted' in statuses}
        denied = {path for path, statuses in rows.items() if 'role forbidden' in statuses}
        summary[mode] = dict(accepted=len(allowed), forbidden=len(denied), both=len(allowed & denied),
                             missing_success=len(rows) - len(allowed), missing_forbidden=len(rows) - len(denied),
                             unobserved=sum(not v for v in rows.values()))
    return dict(revision=revision, source_manifest_sha256=fingerprint, scope=scope, job=job, image=image,
                log_sha256=log_sha, report_sha256=report_sha, tests_each_mode=tests,
                all_permissions_accepted=False, both_modes_identical=first == second, summary=summary,
                entries=len(first), **entries)


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit('请指定服务器检查目录名称，可另填已核对的源码清单指纹')
    try:
        data = read(*sys.argv[1:])
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps(data, separators=(',', ':')))
