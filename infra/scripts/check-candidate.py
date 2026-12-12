"""服务器候选的一次性完整检查；不启动或切换正式服务。"""
import argparse
from contextlib import nullcontext
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import signal
import subprocess
import sys
import time
from uuid import uuid4


REPORTS = ('api-audit.json', 'api-tests.json', 'web-audit.json', 'web-tests.json')
IGNORE_DIRS = {'.git', '__pycache__', '.pytest_cache', '.venv', 'node_modules', 'dist', '.vite'}


class CheckError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def source_files(source):
    result = set()
    for relative in ('apps/api/app', 'apps/api/alembic', 'apps/api/tests', 'apps/web', 'infra'):
        for directory, dirs, files in os.walk(source / relative, followlinks=False):
            require(not any((Path(directory) / name).is_symlink() for name in dirs), '源码目录不能是符号链接')
            dirs[:] = [name for name in dirs if name not in IGNORE_DIRS]
            for name in files:
                if name.endswith(('.pyc', '.tsbuildinfo')):
                    continue
                result.add((Path(directory) / name).relative_to(source).as_posix())
    result.update(('apps/api/alembic.ini', 'apps/api/requirements.txt', 'apps/api/constraints.txt', '.dockerignore'))
    return result


def verify_source(source, manifest_path, expected_sha):
    require(re.fullmatch(r'[0-9a-f]{64}', expected_sha or ''), '请指定已核对的 EXPECTED_SOURCE_MANIFEST_SHA256')
    require(digest(manifest_path) == expected_sha, '源码清单核对码不一致')
    manifest = json.loads(manifest_path.read_text())
    require(re.fullmatch(r'[0-9a-f]{40}', manifest.get('revision', '')), '源码清单须使用完整提交编号')
    files = manifest.get('files')
    require(isinstance(files, dict) and files, '源码清单没有文件')
    require(source_files(source) <= set(files), '源码清单遗漏了应用、测试或检查脚本文件')
    for name, expected in files.items():
        p = PurePosixPath(name)
        require(not p.is_absolute() and '..' not in p.parts and p.as_posix() == name, '源码清单路径无效')
        require(re.fullmatch(r'[0-9a-f]{64}', expected or ''), '源码文件核对码无效')
        require(not any(part.startswith('._') or part == '.DS_Store' or part.endswith('.local.md')
                        or (part.startswith('.env') and part != '.env.example') for part in p.parts), '源码清单含私密或临时文件')
        target = source / name
        require(not any(parent.is_symlink() for parent in [target, *target.parents] if parent != source.parent),
                '源码文件不能通过符号链接读取')
        require(target.is_file() and digest(target) == expected, '源码文件与清单不一致：' + name)
    return manifest


def tree_hashes(root):
    require(root.is_dir(), '缺少网页产物目录')
    result = {}
    for path in root.rglob('*'):
        require(not path.is_symlink(), '网页产物不能是符号链接')
        if path.is_file():
            result[path.relative_to(root).as_posix()] = digest(path)
    require('index.html' in result and len(result) > 1, '网页产物不完整')
    return result


def validate_vitest(report):
    require(report.get('success') is True, '网页完整检查未通过')
    require(report.get('numTotalTests', 0) > 0 and report.get('numPassedTests') == report['numTotalTests'],
            '网页检查没有完整通过全部用例')
    require(all(report.get(key, 0) == 0 for key in ('numFailedTests', 'numFailedTestSuites',
        'numRuntimeErrorTestSuites', 'numPendingTests', 'numTodoTests')), '网页存在失败、异常或未执行项')
    require(report.get('testResults') and all(result.get('status') == 'passed' for result in report['testResults']),
            '网页检查文件尚未全部通过')


def completed_api_checks(path):
    """分开读取两组的最终结果，不能用一组汇总或进度提示代替。"""
    counts = []
    with path.open(errors='replace') as stream:
        for line in stream:
            if line.startswith('运行模式：'):
                counts.append((line.strip().split('：', 1)[1], []))
            match = re.fullmatch(r'(\d+) passed(?:, \d+ warnings?)? in [\d.]+s(?: \([\d:]+\))?', line.strip('= \r\n'))
            if match and counts:
                counts[-1][1].append(int(match[1]))
    require([mode for mode, _ in counts] == ['development', 'production']
            and all(len(values) == 1 and values[0] > 0 for _, values in counts), '后台两组检查结果不完整')
    return [values[0] for _, values in counts]


def verify_full_checks(reports, *, legacy=False):
    api, web = reports['api-tests.json'], reports['web-tests.json']
    require(api.get('modes') == ['development', 'production'] and api.get('migration') == 'head'
            and all(api.get(key) is True for key in ('application_probes', 'payroll_basis', 'temporary_resources_cleaned')),
            '请补齐后台两种设置、升级、工资和清理检查记录')
    if legacy:
        fields = ('frontend_full_tests', 'frontend_full_files', 'static_files_checked')
        require(web.get('build_and_unit_tests') is True and web.get('full_suite_rerun') is True
                and web.get('unhandled_errors') == 0, '旧版网页整套检查资料不足，请重新检查')
    else:
        fields = ('tests', 'test_files', 'artifact_files')
        require(web.get('runtime_exit') == 0 and web.get('unhandled_errors') == 0
                and all(web.get(key) is True for key in ('full_suite', 'artifacts_match', 'runtime_nginx_probe')),
                '网页完整检查、运行结果或发布文件核对未通过')
    require(all(type(web.get(key)) is int and web[key] > 0 for key in fields)
            and web[fields[0]] >= web[fields[1]], '网页用例、文件或产物的数量不完整')


def verify_rollback(state, current_env, inspect):
    for name in ('env.before', 'rollback.json'):
        target = state / name
        require(target.is_file() and not target.is_symlink() and target.stat().st_size > 0, '缺少回退资料')
    require(digest(state / 'env.before') == digest(current_env), '运行配置已变化，请重新备份再切换')
    services = json.loads((state / 'rollback.json').read_text()).get('services')
    require(isinstance(services, dict), '请补齐回退资料中的后台和网页版本')
    for service in ('api', 'web'):
        old = services.get(service, {}).get('image')
        require(isinstance(old, str) and old and not old.startswith('-'), '缺少原版本的回退镜像')
        image = inspect('image', '{{.Id}}', old)
        require(re.fullmatch(r'sha256:[a-f0-9]{64}', image)
                and image == inspect('container', '{{.Image}}', 'hrms-' + service + '-1'),
                '回退资料与当前运行版本不符，请重新核对')


def local_image_id(kind, fmt, name):
    try:
        return subprocess.check_output(['docker', kind, 'inspect', '--format', fmt, name],
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except subprocess.CalledProcessError:
        raise CheckError('无法核对原版本，请确认回退镜像和当前服务均可用') from None


def verify_activation(state, api_image, web_image, *, current_env=Path('.env'), inspect=local_image_id):
    """新候选缺少收尾记录时不能按旧版发布。保留早期分步检查的资料格式。"""
    checked = {}
    for name in REPORTS:
        report = json.loads((state / name).read_text())
        require(report.get('status') == 'PASS' and report.get('image') == (
            api_image if name.startswith('api') else web_image), '验证记录与发布镜像不一致：' + name)
        require(not report.get('not_full_regression') and report.get('full_suite', True) is True,
                '专项检查不能作为整套发布依据：' + name)
        checked[name] = report
    verify_rollback(state, current_env, inspect)
    if (any(os.path.lexists(state / name) for name in ('candidate-run.json', 'candidate-attempt'))
            or 'tested_builder_image' in checked['web-tests.json']
            or 'runtime_nginx_probe' in checked['web-tests.json']):
        verify_release(state, api_image, web_image)
    else:
        verify_full_checks(checked, legacy=True)
        manifest = digest(state / 'source-manifest.json')
        for name, report in checked.items():
            if name.endswith('-audit.json') or 'source_manifest_sha256' in report:
                require(report.get('source_manifest_sha256') == manifest, '旧版验证报告与本次源码不符')


def verify_release(state, api_image, web_image):
    receipt = state / 'candidate-run.json'
    require(receipt.is_file() and not receipt.is_symlink(), '缺少本次完整检查的收尾记录，不能启用')
    record = json.loads(receipt.read_text())
    require(record.get('status') == 'PASS' and record.get('temporary_resources_cleaned') is True,
            '候选检查没有完整收尾，不能启用')
    require(record.get('images', {}).get('api') == api_image and record.get('images', {}).get('web') == web_image,
            '候选检查与待启用镜像不同')
    require(digest(state / 'source-manifest.json') == record['source_manifest_sha256'], '候选源码清单已变化')
    checked = {}
    for name in REPORTS:
        require(digest(state / name) == record.get('report_sha256', {}).get(name), '候选验证记录已变化：' + name)
        report = json.loads((state / name).read_text())
        require(report.get('status') == 'PASS' and report.get('image') == (api_image if name.startswith('api') else web_image),
                '候选验证记录与镜像不一致：' + name)
        require(report.get('source_manifest_sha256') == record['source_manifest_sha256'], '候选记录来源不一致')
        checked[name] = report
    verify_full_checks(checked)
    api_log = state / 'candidate-attempt/api-full.log'
    require(digest(api_log) == record.get('log_sha256', {}).get(api_log.name), '后台完整检查日志已变化')
    counts = completed_api_checks(api_log)
    require(checked['api-tests.json'].get('tests_each_mode', counts) == counts, '后台两组通过数量与原结果不符')
    artifact_path = state / 'candidate-attempt/web-artifacts.json'
    require(digest(artifact_path) == record.get('web_artifact_manifest_sha256'), '已测试网页产物清单已变化')
    artifact = json.loads(artifact_path.read_text())
    require(isinstance(artifact.get('tested_builder'), str)
            and re.fullmatch(r'sha256:[a-f0-9]{64}', artifact['tested_builder'])
            and artifact.get('runtime_image') == web_image
            and artifact.get('tested_builder') == record['images'].get('tested_web_builder')
            and checked['web-tests.json'].get('tested_builder_image') == artifact.get('tested_builder')
            and checked['web-tests.json']['artifact_files'] == len(artifact.get('files', {}))
            and 'index.html' in artifact.get('files', {}) and len(artifact['files']) > 1,
            '已测试网页产物清单与候选镜像不一致')


class CandidateCheck:
    def __init__(self, source, state, tag, *, api_test_memory='768m'):
        self.source, self.state, self.tag = source.resolve(), state.resolve(), tag
        self.work = self.state / 'candidate-attempt'
        self.interrupt_signal = None
        self.cleanup_deadline = None
        self.containers = []
        self.networks = []
        self.stage = 'prepare'
        self.api_test_memory = api_test_memory
        self.record = {'status': 'RUNNING', 'tag': tag, 'started_at_utc': self.now(),
                       'automatic_activation': False}
        self.env = dict(os.environ, DOCKER_BUILDKIT='0')
        self.names = 'hrms-check-' + tag + '-' + uuid4().hex[:8]
        self.record['temporary_resource_prefix'] = self.names

    @staticmethod
    def now():
        return datetime.datetime.now(datetime.timezone.utc).isoformat()

    def interrupted(self, signum, frame):
        # 处理器可能在 Popen 内部持锁时执行，只登记信号。
        self.interrupt_signal = signum

    def check_interruption(self):
        if self.cleanup_deadline is not None:
            require(time.monotonic() < self.cleanup_deadline, '临时资源清理超时')
        elif self.interrupt_signal is not None:
            raise CheckError('检查已中断，不能作为通过结果')

    def stop_child(self, child):
        if child.returncode is not None:
            return
        try:
            os.killpg(child.pid, signal.SIGTERM)
            deadline = time.monotonic() + 30
            # 暂不回收组长，直到向同组残留进程发出最后的停止信号。
            while not os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.1)
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired as exc:
            self.record['unreaped_child_pid'] = child.pid
            raise CheckError('子进程未在期限内退出，请核对受控日志') from exc

    def run(self, command, *, output=None, env=None, check=True):
        self.check_interruption()
        log = self.work / (self.stage + '.log')
        with log.open('ab') as stream:
            # 输出直接写文件，避免退出后仍持有管道的后代拖住本次检查。
            with (output.open('wb') if output else nullcontext(stream)) as stdout:
                child = subprocess.Popen(command, cwd=self.source, env=env or self.env,
                    stdout=stdout, stderr=stream, start_new_session=True)
                try:
                    while True:
                        self.check_interruption()
                        try:
                            code = child.wait(timeout=1)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                except BaseException:
                    self.stop_child(child)
                    raise
        self.check_interruption()
        if check:
            require(code == 0, '检查步骤失败：' + self.stage + '；请查看受控日志')
        return code

    def docker_json(self, command):
        output = self.work / 'docker-query.json'
        self.run(['docker', *command], output=output)
        return json.loads(output.read_text())

    def image_id(self, name):
        return self.docker_json(['image', 'inspect', '--format', '{{json .Id}}', name])

    def build(self, dockerfile, image, manifest, *, target=None, args=()):
        command = ['docker', 'build', '--network', 'default', '--cpu-period', '100000', '--cpu-quota', '100000',
            '--memory', '3g' if target == 'builder' else '768m', '--label', 'org.opencontainers.image.revision=' + manifest['revision'],
            '--label', 'io.hrms.source-manifest-sha256=' + self.record['source_manifest_sha256'],
            '--build-arg', 'SOURCE_REVISION=' + manifest['revision'], '--build-arg',
            'SOURCE_MANIFEST_SHA256=' + self.record['source_manifest_sha256'], '-f', dockerfile, '-t', image]
        if target:
            command += ['--target', target]
        for key, value in args:
            command += ['--build-arg', key + '=' + value]
        self.run([*command, '.'])
        return self.image_id(image)

    def copy_tree(self, image, inside, destination, suffix):
        name = self.names + '-' + suffix
        self.containers.append(name)
        self.run(['docker', 'create', '--name', name, '--label', 'io.hrms.check-run=' + self.names,
                  '--network', 'none', '--entrypoint', 'true', image])
        self.run(['docker', 'cp', name + ':' + inside, str(destination)])
        return tree_hashes(destination)

    def audit(self, image, kind):
        path = self.work / (kind + '-audit.json')
        self.run(['python3', 'infra/scripts/audit-image.py', image, str(self.state / 'source-manifest.json'), kind], output=path)
        report = json.loads(path.read_text())
        require(report.get('status') == 'PASS' and report.get('image') == image, '镜像核对没有通过')
        return report

    def audit_web_sources(self, builder, manifest):
        expected = {name.removeprefix('apps/web/'): sha for name, sha in manifest['files'].items()
                    if name.startswith('apps/web/') and not name.endswith('.md')}
        write_json(self.work / 'web-source-expected.json', expected)
        name = self.names + '-web-source'
        self.containers.append(name)
        self.run(['docker', 'run', '--rm', '--name', name, '--label', 'io.hrms.check-run=' + self.names,
            '--network', 'none', '--read-only',
            '--cpus', '0.5', '--memory', '128m', '--pids-limit', '64',
            '-v', str(self.work / 'web-source-expected.json') + ':/tmp/expected.json:ro',
            '--entrypoint', 'node', builder, '-e',
            "const fs=require('fs'),crypto=require('crypto');const expected=JSON.parse(fs.readFileSync('/tmp/expected.json','utf8'));"
            "const actual={};for(const name of Object.keys(expected)){const p='/build/'+name;"
            "actual[name]=fs.existsSync(p)?crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex'):null;}"
            "process.stdout.write(JSON.stringify(actual));"], output=self.work / 'web-source-actual.json')
        require(json.loads((self.work / 'web-source-actual.json').read_text()) == expected,
                '网页构建镜像的源码与清单逐份核对不一致')

    def cleanup(self):
        self.stage = 'cleanup'
        bad = []
        self.run(['docker', 'info', '--format', '{{.ServerVersion}}'])
        for name in reversed(self.containers):
            # 只清理本次明确登记的名字，不扫描、停止或删除其他应用。
            if self.run(['docker', 'container', 'inspect', '--format', '{{.Id}}', name], check=False) == 0:
                label = self.docker_json(['container', 'inspect', '--format', '{{json (index .Config.Labels "io.hrms.check-run")}}', name])
                if label != self.names:
                    bad.append(name)
                    continue
                if self.run(['docker', 'rm', '-f', name], check=False) != 0:
                    bad.append(name)
        for name in self.networks:
            if self.run(['docker', 'network', 'inspect', '--format', '{{.Id}}', name], check=False) == 0:
                label = self.docker_json(['network', 'inspect', '--format', '{{json (index .Labels "io.hrms.check-run")}}', name])
                if label != self.names:
                    bad.append(name)
                    continue
                if self.run(['docker', 'network', 'rm', name], check=False) != 0:
                    bad.append(name)
        require(not bad, '临时资源尚未清理，不能记为检查通过')
        self.run(['docker', 'info', '--format', '{{.ServerVersion}}'])
        self.record['temporary_resources_cleaned'] = 'unreaped_child_pid' not in self.record

    def execute(self):
        require(platform.system() == 'Linux', '此入口仅在Linux服务器执行，本地不运行')
        require(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}', self.tag) and self.tag != 'latest', '请使用新的唯一候选版本名')
        require(not self.state.is_relative_to(self.source), '检查记录目录须放在源码目录外')
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.state, 0o700)
        require(not any((self.state / name).exists() for name in (*REPORTS, 'candidate-run.json', 'candidate-attempt')),
                '候选名称已有记录，请换新名称，不能覆盖重试')
        require((self.state / 'source-manifest.json').is_file(), '请先放入已核对的source-manifest.json')
        with (self.state / 'candidate-run.json').open('x') as stream:
            json.dump(self.record, stream)
        os.chmod(self.state / 'candidate-run.json', 0o600)
        self.work.mkdir(mode=0o700)
        try:
            self.check_interruption()
            self._execute()
            self.check_interruption()
        except BaseException:
            self.record.update(status='FAIL', failed_stage=self.stage, finished_at_utc=self.now())
            if self.interrupt_signal is not None:
                self.record['interrupt_signal'] = self.interrupt_signal
            self.record['temporary_resources_cleaned'] = False
            write_json(self.state / 'candidate-run.json', self.record)
            self.cleanup_deadline = time.monotonic() + 60
            try:
                self.cleanup()
            except Exception:
                self.record['temporary_resources_cleaned'] = False
            for name in REPORTS:
                if (self.state / name).is_file():
                    os.replace(self.state / name, self.work / ('partial-' + name))
            write_json(self.state / 'candidate-run.json', self.record)
            raise

    def _execute(self):
        manifest_path = self.state / 'source-manifest.json'
        sha = os.environ.get('EXPECTED_SOURCE_MANIFEST_SHA256', '')
        manifest = verify_source(self.source, manifest_path, sha)
        self.record.update(revision=manifest['revision'], source_manifest_sha256=sha)
        self.stage = 'preflight'
        api_tag, web_tag, builder_tag = ('hrms-api:' + self.tag, 'hrms-web:' + self.tag, 'hrms-web-check:' + self.tag)
        for image in (api_tag, web_tag, builder_tag):
            require(self.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', image], check=False) != 0,
                    '候选镜像名称已使用，请换新名称')
        require(os.statvfs(self.source).f_bavail * os.statvfs(self.source).f_frsize >= 5 * 1024**3, '可用磁盘不足5GiB，请先核对空间')
        # 只读现有容器的镜像编号，不保存inspect中的正式配置或口令。
        pg = os.environ.get('POSTGRES_IMAGE') or self.docker_json(['container', 'inspect', '--format', '{{json .Image}}', 'hrms-postgres-1'])
        redis = os.environ.get('REDIS_IMAGE') or self.docker_json(['container', 'inspect', '--format', '{{json .Image}}', 'hrms-redis-1'])
        pg, redis = self.image_id(pg), self.image_id(redis)
        self.stage = 'build-api'
        api = self.build('infra/docker/api.Dockerfile', api_tag, manifest)
        self.audit(api, 'api')
        self.stage = 'orchestrator-protection-tests'
        checks = self.names + '-protection-tests'
        self.containers.append(checks)
        self.run(['docker', 'run', '--rm', '--name', checks, '--label', 'io.hrms.check-run=' + self.names,
            '--network', 'none', '--read-only', '--cpus', '0.5', '--memory', '256m', '--pids-limit', '64',
            '--tmpfs', '/tmp:rw,nosuid,size=32m', '-e', 'PYTHONDONTWRITEBYTECODE=1',
            '-v', str(self.source / 'infra') + ':/infra:ro', '--entrypoint', 'pytest', api,
            '/infra/tests/test_candidate_check.py', '-q', '-p', 'no:cacheprovider'])
        self.record['orchestrator_protection_tests'] = True
        self.stage = 'api-full'
        self.record['api_test_memory'] = self.api_test_memory
        self.containers += [self.names + suffix for suffix in ('-api', '-pg', '-redis')]
        self.networks.append(self.names + '-net')
        self.run(['bash', 'infra/scripts/run-tests.sh'], env=dict(self.env, DEPLOY_DIR=str(self.source),
            API_IMAGE=api, POSTGRES_IMAGE=pg, REDIS_IMAGE=redis, TEST_RUN_KEY=self.names,
            TEST_REPORT=str(self.work / 'api-tests.json'), API_TEST_CPUS='1', API_TEST_MEMORY=self.api_test_memory))
        api_report = json.loads((self.work / 'api-tests.json').read_text())
        require(api_report.get('status') == 'PASS' and api_report.get('image') == api
                and api_report.get('modes') == ['development', 'production']
                and api_report.get('temporary_resources_cleaned') is True, '后台完整检查记录不完整')
        api_report['tests_each_mode'] = completed_api_checks(self.work / 'api-full.log')
        api_report['source_manifest_sha256'] = sha
        write_json(self.work / 'api-tests.json', api_report)
        self.stage = 'build-web'
        builder = self.build('infra/docker/web.Dockerfile', builder_tag, manifest, target='builder')
        self.audit_web_sources(builder, manifest)
        tested_dist = self.copy_tree(builder, '/build/dist', self.work / 'builder-dist', 'builder-files')
        self.stage = 'web-full'
        name = self.names + '-web-test'
        self.containers.append(name)
        self.run(['docker', 'create', '--name', name, '--label', 'io.hrms.check-run=' + self.names,
            '--network', 'none', '--cpus', '1', '--memory', '3g',
            '--pids-limit', '128', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--tmpfs', '/tmp:rw,nosuid,size=128m', '--entrypoint', 'sh', builder, '-ec',
            'npm run test -- --maxWorkers=1 --minWorkers=1 --no-file-parallelism --dangerouslyIgnoreUnhandledErrors=false --reporter=default --reporter=json --testTimeout=180000 --hookTimeout=180000 --outputFile=/build/candidate-vitest.json'])
        started = self.run(['docker', 'start', '-a', name], check=False)
        result = self.docker_json(['container', 'inspect', '--format', '{{json .State}}', name])
        self.run(['docker', 'cp', name + ':/build/candidate-vitest.json', str(self.work / 'vitest.json')], check=False)
        require(started == 0 and result.get('ExitCode') == 0 and not result.get('OOMKilled') and not result.get('Running'), '网页完整检查退出失败')
        vitest = json.loads((self.work / 'vitest.json').read_text())
        validate_vitest(vitest)
        # 容器结束后临时内存盘会释放。报告保存在容器自身可写层，取回后随容器清理。
        expected_tests = {str(f.relative_to(self.source / 'apps/web')) for f in
                          (self.source / 'apps/web/src').rglob('*') if f.is_file()
                          and re.search(r'\.(test|spec)\.[cm]?[jt]sx?$', f.name)}
        reported_tests = {item['name'].removeprefix('/build/') for item in vitest['testResults']}
        require(bool(expected_tests) and expected_tests == reported_tests, '网页检查文件与本版应运行清单不符')
        require(not re.search(r'Vitest caught [1-9][0-9]* unhandled error',
                              (self.work / 'web-full.log').read_text(errors='replace')),
                '网页存在未处理异常，不能只按用例通过数记通过')
        self.run(['docker', 'cp', name + ':/build/dist', str(self.work / 'after-tests-dist')])
        require(tree_hashes(self.work / 'after-tests-dist') == tested_dist, '网页测试期间构建产物发生变化')
        self.stage = 'package-web'
        web = self.build('infra/docker/web-tested.Dockerfile', web_tag, manifest, args=[('TESTED_WEB_IMAGE', builder)])
        self.audit(web, 'web')
        runtime_dist = self.copy_tree(web, '/usr/share/nginx/html', self.work / 'runtime-dist', 'runtime-files')
        require(runtime_dist == tested_dist, '网页运行镜像与已测试产物逐份核对不一致')
        self.stage = 'web-runtime-probe'
        probe = self.names + '-web-probe'
        self.containers.append(probe)
        self.run(['docker', 'run', '--rm', '--name', probe, '--label', 'io.hrms.check-run=' + self.names,
            '--network', 'none', '--read-only',
            '--cpus', '0.5', '--memory', '128m', '--pids-limit', '64', '--security-opt', 'no-new-privileges',
            '--tmpfs', '/var/cache/nginx:rw,nosuid,size=16m', '--tmpfs', '/var/run:rw,nosuid,size=4m',
            '--tmpfs', '/tmp:rw,nosuid,size=16m', '--entrypoint', 'sh', web, '-ec',
            "nginx -t >&2; nginx >&2; trap 'nginx -s quit >&2' EXIT; "
            "wget -qO /tmp/index.html http://127.0.0.1/; sha256sum /tmp/index.html"],
            output=self.work / 'web-runtime-index.sha256')
        require((self.work / 'web-runtime-index.sha256').read_text().split()[0] == tested_dist['index.html'],
                '网页运行镜像实际返回的首页与已测试首页不同')
        write_json(self.work / 'web-artifacts.json', {'tested_builder': builder, 'runtime_image': web, 'files': tested_dist})
        write_json(self.work / 'web-tests.json', dict(status='PASS', image=web, tested_builder_image=builder,
            source_manifest_sha256=sha, full_suite=True, tests=vitest['numTotalTests'],
            test_files=len(vitest['testResults']), artifact_files=len(tested_dist),
            artifacts_match=True, runtime_exit=0, runtime_nginx_probe=True, unhandled_errors=0))
        self.stage = 'final-verify'
        verify_source(self.source, manifest_path, sha)
        require(self.image_id(api_tag) == api and self.image_id(web_tag) == web and self.image_id(builder_tag) == builder,
                '检查期间镜像标签发生变化')
        self.cleanup()
        self.record.update(images={'api': api, 'web': web, 'tested_web_builder': builder},
            infrastructure_images={'postgres': pg, 'redis': redis})
        self.record['log_sha256'] = {path.name: digest(path) for path in sorted(self.work.glob('*.log'))}
        self.record['web_artifact_manifest_sha256'] = digest(self.work / 'web-artifacts.json')
        # 四报告最后才复制；最终PASS更晚写入，activate同时检查此标记及全部指纹。
        for report in REPORTS:
            write_json(self.state / report, json.loads((self.work / report).read_text()))
        self.record['report_sha256'] = {name: digest(self.state / name) for name in REPORTS}
        self.check_interruption()
        self.record.update(status='PASS', finished_at_utc=self.now())
        write_json(self.state / 'candidate-run.json', self.record)
        verify_release(self.state, api, web)
        print('候选检查通过，尚未启用。记录：' + str(self.state / 'candidate-run.json'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check')
    check.add_argument('--source', type=Path, required=True)
    check.add_argument('--state', type=Path, required=True)
    check.add_argument('--tag', required=True)
    check.add_argument('--api-test-memory', choices=('768m', '2g'), default='768m',
                       help='隔离后台测试容器的内存上限')
    gate = commands.add_parser('verify-release')
    gate.add_argument('--state', type=Path, required=True)
    gate.add_argument('--api-image', required=True)
    gate.add_argument('--web-image', required=True)
    gate.add_argument('--for-activation', action='store_true', help='切换前同时核对回退资料和旧版分步记录')
    args = parser.parse_args()
    if args.command == 'verify-release':
        validate = verify_activation if args.for_activation else verify_release
        validate(args.state, args.api_image, args.web_image)
        return
    require(platform.system() == 'Linux', '仅在Linux服务器执行')
    # 使用现有服务器/tmp文件锁，不安装服务；不同候选也不能同时占满主机。
    descriptor = os.open('/tmp/hrms-candidate-check.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'a') as lock:
        require(os.fstat(lock.fileno()).st_uid == os.getuid(), '当前服务器账号不能接手这项检查，请联系系统管理员核对权限')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CheckError('另一候选检查正在运行，请等它结束') from None
        runner = CandidateCheck(args.source, args.state, args.tag, api_test_memory=args.api_test_memory)

        signal.signal(signal.SIGINT, runner.interrupted)
        signal.signal(signal.SIGTERM, runner.interrupted)
        runner.execute()


if __name__ == '__main__':
    try:
        main()
    except (CheckError, OSError, ValueError, KeyError) as exc:
        print('候选检查未通过：' + str(exc), file=sys.stderr)
        sys.exit(1)
