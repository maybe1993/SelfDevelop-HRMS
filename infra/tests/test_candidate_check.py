"""候选检查的失败保护；仅供服务器运行，无Docker或应用依赖。"""
import importlib.util
import json
import os
from pathlib import Path
import signal
import sys

import pytest

spec = importlib.util.spec_from_file_location('candidate_check', Path(__file__).resolve().parents[1] / 'scripts/check-candidate.py')
candidate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate)


@pytest.fixture
def source_case(tmp_path):
    root = tmp_path / 'source'
    root.mkdir()
    files = [
        'apps/api/app/main.py', 'apps/api/alembic/versions/0001.py', 'apps/api/tests/test_example.py',
        'apps/web/src/main.ts', 'infra/scripts/check-candidate.py',
        'apps/api/alembic.ini', 'apps/api/requirements.txt', 'apps/api/constraints.txt', '.dockerignore',
    ]
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('合成检查内容\n')
    state = tmp_path / 'release'
    state.mkdir()
    manifest = state / 'source-manifest.json'
    manifest.write_text(json.dumps({'revision': 'a' * 40,
        'files': {name: candidate.digest(root / name) for name in files}}))
    return root, state, manifest, candidate.digest(manifest)


def test_source_requires_matching_complete_manifest(source_case):
    root, _, manifest, sha = source_case
    assert candidate.verify_source(root, manifest, sha)['revision'] == 'a' * 40
    (root / 'apps/api/app/unlisted.py').write_text('unexpected')
    with pytest.raises(candidate.CheckError, match='遗漏'):
        candidate.verify_source(root, manifest, sha)


@pytest.mark.parametrize('change', ['source', 'manifest', 'symlink'])
def test_changed_or_redirected_source_is_rejected(source_case, change):
    root, _, manifest, sha = source_case
    path = root / 'apps/web/src/main.ts'
    if change == 'source':
        path.write_text('changed')
    elif change == 'manifest':
        manifest.write_text(manifest.read_text() + '\n')
    else:
        outside = root.parent / 'outside.ts'
        outside.write_text(path.read_text())
        path.unlink()
        path.symlink_to(outside)
    with pytest.raises(candidate.CheckError):
        candidate.verify_source(root, manifest, sha)


def passed_vitest():
    return {'success': True, 'numTotalTests': 2, 'numPassedTests': 2,
            'testResults': [{'status': 'passed'}]}


@pytest.mark.parametrize('field,value', [
    ('success', False), ('numTotalTests', 0), ('numPassedTests', 1),
    ('numRuntimeErrorTestSuites', 1), ('numPendingTests', 1), ('numTodoTests', 1),
])
def test_exit_zero_alone_does_not_mean_web_pass(field, value):
    report = passed_vitest()
    candidate.validate_vitest(report)
    report[field] = value
    with pytest.raises(candidate.CheckError):
        candidate.validate_vitest(report)


def prepare_gate(source_case):
    _, state, _, sha = source_case
    images = {'api': 'sha256:' + '1' * 64, 'web': 'sha256:' + '2' * 64,
              'tested_web_builder': 'sha256:' + '4' * 64}
    for name in candidate.REPORTS:
        candidate.write_json(state / name, {'status': 'PASS', 'source_manifest_sha256': sha,
            'image': images['api' if name.startswith('api') else 'web']})
    for filename, fields in [
        ('api-tests.json', dict(modes=['development', 'production'], migration='head',
                                application_probes=True, payroll_basis=True, temporary_resources_cleaned=True)),
        ('web-tests.json', dict(full_suite=True, tests=3, test_files=2, artifact_files=2,
                                runtime_exit=0, runtime_nginx_probe=True, unhandled_errors=0,
                                artifacts_match=True, tested_builder_image=images['tested_web_builder'])),
    ]:
        report = state / filename
        candidate.write_json(report, {**json.loads(report.read_text()), **fields})
    artifact = state / 'candidate-attempt/web-artifacts.json'
    artifact.parent.mkdir()
    api_log = artifact.with_name('api-full.log')
    api_log.write_text('运行模式：development\n2 passed, 1 warning in 3.12s\n'
                       '运行模式：production\n2 passed, 25 warnings in 10269.56s (2:51:09)\n')
    candidate.write_json(artifact, {'runtime_image': images['web'], 'tested_builder': images['tested_web_builder'],
        'files': {'index.html': '5' * 64, 'main.js': '6' * 64}})
    record = {'status': 'PASS', 'temporary_resources_cleaned': True, 'images': images,
              'source_manifest_sha256': sha,
              'log_sha256': {api_log.name: candidate.digest(api_log)},
              'web_artifact_manifest_sha256': candidate.digest(artifact),
              'report_sha256': {name: candidate.digest(state / name) for name in candidate.REPORTS}}
    candidate.write_json(state / 'candidate-run.json', record)
    return state, images, record


@pytest.mark.parametrize('changed', ['web-tests.json', 'candidate-attempt/web-artifacts.json'])
def test_complete_gate_passes_but_changed_record_does_not(source_case, changed):
    state, images, _ = prepare_gate(source_case)
    candidate.verify_release(state, images['api'], images['web'])
    (state / changed).write_text((state / changed).read_text() + '\n')
    with pytest.raises(candidate.CheckError, match='已变化'):
        candidate.verify_release(state, images['api'], images['web'])


@pytest.mark.parametrize('status,clean', [('RUNNING', False), ('FAIL', True), ('PASS', False)])
def test_partial_failed_or_unclean_run_never_opens_gate(source_case, status, clean):
    state, images, record = prepare_gate(source_case)
    record.update(status=status, temporary_resources_cleaned=clean)
    candidate.write_json(state / 'candidate-run.json', record)
    with pytest.raises(candidate.CheckError, match='完整收尾'):
        candidate.verify_release(state, images['api'], images['web'])


def test_different_runtime_image_never_opens_gate(source_case):
    state, images, _ = prepare_gate(source_case)
    with pytest.raises(candidate.CheckError, match='镜像不同'):
        candidate.verify_release(state, images['api'], 'sha256:' + '3' * 64)


def test_tree_comparison_detects_extra_runtime_page(tmp_path):
    root = tmp_path / 'dist'
    root.mkdir()
    (root / 'index.html').write_text('test')
    (root / 'main.js').write_text('test')
    tested = candidate.tree_hashes(root)
    (root / '50x.html').write_text('unexpected default nginx page')
    assert candidate.tree_hashes(root) != tested


def test_failed_publish_preserves_evidence_and_removes_usable_reports(source_case, monkeypatch):
    root, state, _, _ = source_case
    monkeypatch.setattr(candidate.platform, 'system', lambda: 'Linux')
    runner = candidate.CandidateCheck(root, state, 'synthetic-unique')

    def incomplete():
        runner.stage = 'synthetic-failure'
        candidate.write_json(state / 'api-tests.json', {'status': 'PASS'})
        raise candidate.CheckError('合成中断')

    monkeypatch.setattr(runner, '_execute', incomplete)
    monkeypatch.setattr(runner, 'cleanup', lambda: runner.record.update(temporary_resources_cleaned=True))
    with pytest.raises(candidate.CheckError, match='合成中断'):
        runner.execute()
    assert json.loads((state / 'candidate-run.json').read_text())['status'] == 'FAIL'
    assert not any((state / name).exists() for name in candidate.REPORTS)
    assert (state / 'candidate-attempt/partial-api-tests.json').is_file()
    with pytest.raises(candidate.CheckError, match='已有记录'):
        runner.execute()


def test_interrupt_before_first_command_fails_closed(source_case, monkeypatch):
    root, state, _, _ = source_case
    runner = candidate.CandidateCheck(root, state, 'early-interrupt')
    monkeypatch.setattr(runner, '_execute', lambda: pytest.fail('中断后不应启动检查命令'))
    monkeypatch.setattr(runner, 'cleanup', lambda: None)
    runner.interrupted(signal.SIGTERM, None)
    with pytest.raises(candidate.CheckError, match='已中断'):
        runner.execute()
    record = json.loads((state / 'candidate-run.json').read_text())
    assert record['status'] == 'FAIL' and record['failed_stage'] == 'prepare'
    with pytest.raises(candidate.CheckError, match='完整收尾'):
        candidate.verify_release(state, 'api', 'web')


def test_interrupt_during_wait_reaps_child_and_handles_second_signal(source_case, monkeypatch):
    root, state, _, _ = source_case
    runner = candidate.CandidateCheck(root, state, 'interrupt-during-wait')
    pid_file = state / 'child.pid'
    program = '''
import os, signal, sys
from pathlib import Path

def terminate(signum, frame):
    os.kill(os.getppid(), signal.SIGINT)
    sys.exit(0)

signal.signal(signal.SIGTERM, terminate)
Path(sys.argv[1]).write_text(str(os.getpid()))
os.kill(os.getppid(), signal.SIGTERM)
while True:
    signal.pause()
'''
    monkeypatch.setattr(runner, '_execute', lambda: runner.run([sys.executable, '-c', program, str(pid_file)]))

    def cleanup():
        assert json.loads((state / 'candidate-run.json').read_text())['status'] == 'FAIL'
        runner.run([sys.executable, '-c', 'pass'])
        runner.record['temporary_resources_cleaned'] = True

    monkeypatch.setattr(runner, 'cleanup', cleanup)
    previous = {sig: signal.signal(sig, runner.interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with pytest.raises(candidate.CheckError, match='已中断'):
            runner.execute()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    with pytest.raises(ChildProcessError):
        os.waitpid(int(pid_file.read_text()), os.WNOHANG)
    record = json.loads((state / 'candidate-run.json').read_text())
    assert record['status'] == 'FAIL' and record['temporary_resources_cleaned'] is True
    assert runner.interrupt_signal == signal.SIGINT
    with pytest.raises(candidate.CheckError, match='完整收尾'):
        candidate.verify_release(state, 'api', 'web')


@pytest.mark.parametrize('missing', ['receipt', 'attempt_and_receipt', 'link', 'rollback', 'env'])
def test_activation_requires_original_candidate_record_and_rollback_files(source_case, missing):
    state, images, record = prepare_gate(source_case)
    web = state / 'web-tests.json'
    candidate.write_json(web, dict(json.loads(web.read_text()), tested_builder_image=images['tested_web_builder']))
    record['report_sha256'][web.name] = candidate.digest(web)
    receipt = state / 'candidate-run.json'
    candidate.write_json(receipt, record)
    rollback_case(state)
    check_activation(state, images)
    if missing in ('receipt', 'attempt_and_receipt', 'link'):
        original = receipt.rename(state / 'elsewhere')
        if missing == 'attempt_and_receipt':
            (state / 'candidate-attempt').rename(state / 'archived')
        if missing == 'link':
            receipt.symlink_to(original)
    else:
        (state / ('env.before' if missing == 'env' else 'rollback.json')).unlink()
    with pytest.raises(candidate.CheckError, match='收尾记录|回退资料'):
        check_activation(state, images)


def test_legacy_activation_keeps_separate_reports_but_rejects_targeted_only(source_case):
    state, images, _ = prepare_gate(source_case)
    (state / 'candidate-run.json').unlink()
    attempt = state / 'candidate-attempt'
    rollback_case(state)
    with pytest.raises(candidate.CheckError, match='收尾记录'):
        check_activation(state, images)
    attempt.rename(state / 'archived')
    path = state / 'web-tests.json'
    old = json.loads(path.read_text())
    legacy = {key: old[key] for key in ['image', 'status']}
    candidate.write_json(path, legacy)
    with pytest.raises(candidate.CheckError, match='旧版网页'):
        check_activation(state, images)
    candidate.write_json(path, dict(legacy, full_suite_rerun=True, build_and_unit_tests=True,
                                   unhandled_errors=0, frontend_full_files=2, frontend_full_tests=3, static_files_checked=2))
    check_activation(state, images)
    report = state / 'api-tests.json'
    candidate.write_json(report, dict(json.loads(report.read_text()), not_full_regression=True))
    with pytest.raises(candidate.CheckError, match='专项检查'):
        check_activation(state, images)


def rollback_case(state):
    for name in ('env.before', 'active.env'):
        (state / name).write_text('IMAGE_TAG=previous')
    candidate.write_json(state / 'rollback.json', {'services': {
        'api': {'image': 'old-api'}, 'web': {'image': 'old-web'}}})


def check_activation(state, images):
    def inspect(kind, fmt, name):
        return 'sha256:' + {'hrms-api-1': '5', 'old-api': '5', 'hrms-web-1': '6', 'old-web': '6'}[name] * 64

    candidate.verify_activation(state, images['api'], images['web'], current_env=state / 'active.env', inspect=inspect)


@pytest.mark.parametrize('change', ['empty', 'wrong', 'stale'])
def test_activation_needs_rollback_for_both_running_services(source_case, change):
    state, images, _ = prepare_gate(source_case)
    rollback_case(state)
    path = state / 'rollback.json'
    if change == 'empty':
        candidate.write_json(path, {})
    elif change == 'wrong':
        config = json.loads(path.read_text())
        config['services']['web']['image'] = 'old-api'
        candidate.write_json(path, config)
    else:
        (state / 'active.env').write_text('IMAGE_TAG=changed')
    with pytest.raises(candidate.CheckError, match='回退资料|运行配置'):
        check_activation(state, images)


@pytest.mark.parametrize('kind,key,value', [
    ('api', 'modes', ['development']), ('api', 'temporary_resources_cleaned', False),
    ('api', 'application_probes', False), ('api', 'payroll_basis', False),
    ('web', 'tests', 0), ('web', 'test_files', 4), ('web', 'artifact_files', 42),
    ('web', 'full_suite', False), ('web', 'unhandled_errors', 1), ('web', 'runtime_nginx_probe', False),
    ('web', 'tested_builder_image', 'wrong'), ('web', 'runtime_exit', 1),
])
def test_even_matching_digests_require_complete_results(source_case, kind, key, value):
    state, images, record = prepare_gate(source_case)
    path = state / (kind + '-tests.json')
    candidate.write_json(path, {**json.loads(path.read_text()), key: value})
    record['report_sha256'][path.name] = candidate.digest(path)
    candidate.write_json(state / 'candidate-run.json', record)
    with pytest.raises(candidate.CheckError):
        candidate.verify_release(state, images['api'], images['web'])


@pytest.mark.parametrize('second', ['0 passed in 1s', '2 failed, 3 passed in 1s', '3 passed in 2.3s\n3 passed in 2.3s', ''])
def test_incomplete_api_log_cannot_supply_totals(tmp_path, second):
    log = tmp_path / 'api-full.log'
    log.write_text('运行模式：development\n3 passed in 2.3s\n运行模式：production\n' + second)
    with pytest.raises(candidate.CheckError, match='两组检查结果'):
        candidate.completed_api_checks(log)


@pytest.mark.parametrize('missing', ['builder', 'count', 'log'])
def test_matching_final_reports_still_need_builder_and_correct_totals(source_case, missing):
    state, images, record = prepare_gate(source_case)
    if missing == 'builder':
        del images['tested_web_builder']
        web = state / 'web-tests.json'
        report = json.loads(web.read_text())
        del report['tested_builder_image']
        candidate.write_json(web, report)
        record['report_sha256'][web.name] = candidate.digest(web)
        path = state / 'candidate-attempt/web-artifacts.json'
        artifact = json.loads(path.read_text())
        del artifact['tested_builder']
        candidate.write_json(path, artifact)
        record['web_artifact_manifest_sha256'] = candidate.digest(path)
    elif missing == 'count':
        api = state / 'api-tests.json'
        candidate.write_json(api, dict(json.loads(api.read_text()), tests_each_mode=[2, 1]))
        record['report_sha256'][api.name] = candidate.digest(api)
    else:
        (state / 'candidate-attempt/api-full.log').write_text('missing')
    candidate.write_json(state / 'candidate-run.json', record)
    with pytest.raises(candidate.CheckError, match='产物清单|通过数量|检查日志'):
        candidate.verify_release(state, images['api'], images['web'])
