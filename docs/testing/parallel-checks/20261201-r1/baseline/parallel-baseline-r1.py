from pathlib import Path
import json,os,subprocess,shutil,re,hashlib
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-roles-attendance-baseline-20261201-r1');p.chmod(0o700)
base=p.parent/'annual-recheck-api-fe750e6-20261201-r3';m=json.loads((base/'source-manifest.json').read_text());image=json.loads((base/'api-audit.json').read_text())['image']
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h,n
source=p/'fixture-source';tests=source/'apps/api/tests';shutil.copytree(base/'source/apps/api/tests',tests)
for f in source.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
new={}
for name in ['test_training_write_access.py','test_attendance_cross_period_batch.py']:
 assert not (tests/name).exists();shutil.copyfile(p/name,tests/name);(tests/name).chmod(0o644)
 new[name]=hashlib.sha256((tests/name).read_bytes()).hexdigest()
assert new['test_training_write_access.py']=='2e0901214094a822043e755f7a04a0599dd6a1af13512c0f71432bb4c1278b21'
script=(base/'source/infra/scripts/run-tests.sh').read_text().replace('for mode in development production; do','for mode in development; do')
script=script.replace('pytest /app/tests -q','pytest -v /app/tests/test_training_write_access.py /app/tests/test_attendance_cross_period_batch.py')
(p/'baseline.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(source),API_IMAGE=image,TEST_REPORT=str(p/'probes.json'))
with(p/'baseline.log').open('x')as out:r=subprocess.run(['bash',str(p/'baseline.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'baseline.exit').write_text(str(r.returncode)+'\n');s=(p/'baseline.log').read_text()
cases={match[0].strip():match[1] for match in re.findall(r'^([^\n]*test_(?:training_write_access|attendance_cross_period_batch)\.py::\S+)\s+(PASSED|FAILED|ERROR)',s,re.M)}
failed=re.findall(r'^FAILED ([^\s]+)',s,re.M);errors=re.findall(r'^ERROR ([^\s]+)',s,re.M)
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h,n
report=dict(status='REPRODUCED' if r.returncode==1 and failed and not errors else 'PASS' if r.returncode==0 else 'NEEDS_REVIEW',scope='UNCHANGED_R3_IMAGE_TRAINING_BASELINE_AND_CROSS_YEAR_ATTENDANCE_COMBINATION_ONLY',image=image,mode='development',runner_exit=r.returncode,passed_counts=re.findall(r'(\d+) passed',s),failed_cases=failed,error_cases=errors,cases=cases,assertion_status_lines=[line for line in s.splitlines() if re.match(r'^E\s+assert \d+ == \d+',line)],new_test_fingerprints=new,existing_593_sources_unchanged=True,application_unchanged=True,formal_unchanged=True,demo_unchanged=True,not_full_or_safari_acceptance=True,log_sha256=hashlib.sha256(s.encode()).hexdigest())
(p/'baseline-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps(report,ensure_ascii=False))
