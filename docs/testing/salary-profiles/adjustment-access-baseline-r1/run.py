from pathlib import Path
import json,hashlib,shutil,subprocess,os,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/payroll-adjustment-access-baseline-20261130-r1')
original=p.parent/'annual-payroll-2c6969d-20261130-r3'
m=json.loads((original/'source-manifest.json').read_text())
for n,h in m['files'].items():assert hashlib.sha256((original/'source'/n).read_bytes()).hexdigest()==h,n
image=json.loads((original/'api-audit.json').read_text())['image']
assert image=='sha256:f012a2eb9b77bee07cd2c0f420cd64547c88e1c5b5b91c1deba69b0233fbea68'
tests=p/'source/apps/api/tests';tests.parent.mkdir(parents=True)
shutil.copytree(original/'source/apps/api/tests',tests)
shutil.copy2(p/'test_adjustment_waiting_access.py',tests/'test_adjustment_waiting_access.py')
script=(original/'source/infra/scripts/run-tests.sh').read_text()
script=script.replace('for mode in development production; do','for mode in development; do')
script=re.sub(r'run_api pytest [^\n]*','run_api pytest /app/tests/test_adjustment_waiting_access.py -q -p no:cacheprovider',script)
(p/'checks.sh').write_text(script)
with (p/'checks.private.log').open('x') as log:
 r=subprocess.run(['bash',str(p/'checks.sh')],env=dict(os.environ,DEPLOY_DIR=str(p/'source'),API_IMAGE=image,TEST_REPORT=str(p/'probes.json')),stdout=log,stderr=subprocess.STDOUT)
(p/'checks.exit').write_text(str(r.returncode)+'\n')
raw=(p/'checks.private.log').read_text()
report=dict(status='NEEDS-FIX',scope='PAYROLL_ADJUSTMENT_WAITING_ACCESS_BASELINE_ONLY',application_image=image,application_unchanged=True,formal_not_changed=True,exit_code=r.returncode,log_sha256=hashlib.sha256((p/'checks.private.log').read_bytes()).hexdigest())
if r.returncode==1 and re.search(r'1 failed, 1 passed',raw) and '201 == 401' in raw:
 report.update(status='REPRODUCED',control_passed=True,revoked_waiting_request_saved=True,failed=1,passed=1)
elif r.returncode==0:report.update(status='PASS',revoked_waiting_request_refused=True)
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
