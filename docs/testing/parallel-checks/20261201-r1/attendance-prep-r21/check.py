"""在独立服务器临时库复验 R18 的 50 项，使用应用文件相同的 R20 镜像。"""
from pathlib import Path
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile

def run():
    work = Path(__file__).resolve().parent
    prior = work.parent / 'parallel-read-385fbcd-20261201-r20'
    plan = json.loads((work / 'selection.json').read_bytes())
    manifest = json.loads((work / 'source-manifest.json').read_bytes())
    old = json.loads((prior / 'source-manifest.json').read_bytes())
    image = json.loads((prior / 'api-audit.json').read_bytes())['image']
    assert manifest['revision'] == plan['revision']
    files = manifest['files']
    assert len(files) == 673 and len(old['files']) == 672 and set(old['files']) <= set(files)
    changed = set(plan['changed'])
    assert changed == {k for k,v in files.items() if old['files'].get(k) != v}
    assert len(changed) == 6 and all(k.startswith('apps/api/tests/') for k in changed)
    assert subprocess.check_output(['docker','image','inspect',image,'--format','{{.Id}}'],text=True).strip() == image
    src = work / 'source'
    src.mkdir()
    with tarfile.open(work / 'test-updates.tar.gz') as archive:
        names = archive.getmembers()
        assert len(names) == len(changed) and {n.name for n in names} == changed
        for n in names:
            assert n.isfile() and '..' not in Path(n.name).parts and not Path(n.name).is_absolute()
            target = src / n.name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(archive.extractfile(n).read())
    for name in files.keys() - changed:
        target = src / name
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(prior/'source'/name,target)
    def verify():
        for name, expected in files.items():
            assert hashlib.sha256((src/name).read_bytes()).hexdigest() == expected, name
    verify()
    for path in src.rglob('*'):
        path.chmod(0o755 if path.is_dir() else 0o644)
    cases = plan['cases']
    assert len(cases) == len(set(cases)) == 50
    for case in cases:
        file, name = case.split('::',1)
        assert re.fullmatch(r'tests/test_[a-z_0-9]+\.py',file) and (src/'apps/api'/file).is_file() and name.startswith('test_')
    script = (src/'infra/scripts/run-tests.sh').read_text()
    assert script.count('pytest /app/tests -q') == script.count('--cpus 0.75') == 1
    script = script.replace('pytest /app/tests -q','pytest -v '+shlex.join(['/app/'+n for n in cases]))
    script = script.replace('--cpus 0.75','--cpus 1')
    (work/'targeted.sh').write_text(script)
    env = dict(os.environ,DEPLOY_DIR=str(src),API_IMAGE=image,TEST_REPORT=str(work/'probes.json'))
    with (work/'targeted.log').open('x') as output:
        result = subprocess.run(['bash',str(work/'targeted.sh')],env=env,stdout=output,stderr=subprocess.STDOUT)
    verify()
    raw = (work/'targeted.log').read_text(errors='replace')
    counts = [int(x) for x in re.findall(r'(\d+) passed',raw)]
    passed = result.returncode == 0 and counts == [50,50] and not re.search(r'\d+ skipped',raw) and (work/'probes.json').is_file()
    report = dict(status='PASS' if passed else 'NEEDS_REVIEW',scope='R18_ORIGINAL_FIVE_FAILURES_AND_45_SETUP_ERRORS_ONLY',
        revision=manifest['revision'],base_image=image,source_files=len(files),source_verified_before_after=True,
        application_files_identical_to_R20=True,tests_per_completed_summary=counts,pytest_script_exit=result.returncode,
        log_sha256=hashlib.sha256((work/'targeted.log').read_bytes()).hexdigest(),full_regression=False)
    (work/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    return 0 if passed else 1

if __name__ == '__main__':
    os.umask(0o077)
    code = 1
    try:
        code = run()
    finally:
        Path(__file__).resolve().with_name('runner.exit').write_text(str(code)+'\n')
    raise SystemExit(code)
