"""候选检查的失败保护；仅供服务器运行，无Docker或应用依赖。"""
import importlib.util
import json
from pathlib import Path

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
    artifact = state / 'candidate-attempt/web-artifacts.json'
    artifact.parent.mkdir()
    candidate.write_json(artifact, {'runtime_image': images['web'], 'tested_builder': images['tested_web_builder'],
        'files': {'index.html': '5' * 64, 'main.js': '6' * 64}})
    record = {'status': 'PASS', 'temporary_resources_cleaned': True, 'images': images,
              'source_manifest_sha256': sha,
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
