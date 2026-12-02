"""按同版原测试次序，单独核实中断前的九个标记。"""
import os, json, subprocess, re, hashlib
from pathlib import Path

base=Path('/opt/hrms-release-backups/demo-period-flex-ef660b16-20261202-r2-api')
out=Path.cwd()
manifest=json.loads((base/'source-manifest.json').read_text())
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def verify():
    for name,expected in manifest['files'].items():
        path=(base/'source'/name).resolve()
        assert path.is_relative_to(base/'source') and digest(path)==expected,name
verify()
target=json.loads((base/'api-targeted-verification.json').read_text())
assert target['status']=='PASS' and target['source_revision']==manifest['revision']
diag=json.loads((out/'original-position-diagnostic.json').read_text())
nodes=[x['node'] for x in diag['suspected_failures']]
assert len(nodes)==9 and all(re.fullmatch(r'tests/test_[a-z0-9_]+\.py::[a-z0-9_]+(?:\[[a-z0-9_]+\])?',x) for x in nodes)
script=(base/'source/infra/scripts/run-tests.sh').read_text()
old='  run_api pytest /app/tests -q -p no:cacheprovider'
assert script.count(old)==1
script=script.replace('for mode in development production; do','for mode in development; do')
script=script.replace(old,'  run_api pytest '+' '.join("'/app/"+x+"'" for x in nodes)+" -q --tb=line -p no:cacheprovider")
path=out/'diagnostic-first.sh'
with path.open('x') as f:f.write(script)
env=dict(os.environ,DEPLOY_DIR=str(base/'source'),API_IMAGE=target['image'],TEST_RUN_KEY='hrms-check-period-ef660b16-nine-r1',TEST_REPORT=str(out/'diagnostic-probes.json'),API_TEST_CPUS='0.65',API_TEST_MEMORY='640m')
log_path=out/'diagnostic-first.log'
with log_path.open('x') as log:
    result=subprocess.run(['bash',str(path)],env=env,stdout=log,stderr=subprocess.STDOUT)
verify()
raw=log_path.read_text(errors='replace')
report=dict(status='PASS' if result.returncode==0 else 'NEEDS_REVIEW',revision=manifest['revision'],image=target['image'],mode='development',exit=result.returncode,candidate_cases=nodes,failed_cases=[line.split(' - ',1)[0].removeprefix('FAILED ') for line in raw.splitlines() if line.startswith('FAILED ')],counts=re.findall(r'(\d+ (?:failed|passed|errors?))\b',raw),log_sha256=digest(log_path),source_files=len(manifest['files']))
with (out/'diagnostic-first-result.json').open('x') as f:json.dump(report,f,indent=2)
