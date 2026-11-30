from pathlib import Path
import json,subprocess,os,shutil,re,hashlib
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-partial-history-baseline-20261130-r1');base=p.parent/'employment-calendar-04b4fd4-20261130-r1';source=p/'source';shutil.copytree(base/'source',source)
probe=source/'apps/api/tests/test_balance_partial_history_baseline.py';shutil.copy2(p/probe.name,probe);probe.chmod(0o644)
image=json.loads((base/'api-audit.json').read_text())['image']
script=(source/'infra/scripts/run-tests.sh').read_text();script=re.sub(r'run_api pytest [^\n]*','run_api pytest /app/tests/test_balance_partial_history_baseline.py -q -p no:cacheprovider',script)
script=script.replace('--cpus 0.75','--cpus 0.5');(p/'checks.sh').write_text(script)
with(p/'baseline.log').open('x')as log:r=subprocess.run(['bash',str(p/'checks.sh')],env=dict(os.environ,DEPLOY_DIR=str(source),API_IMAGE=image,TEST_REPORT=str(p/'unused-probes.json')),stdout=log,stderr=subprocess.STDOUT)
(p/'baseline.exit').write_text(str(r.returncode)+'\n');s=(p/'baseline.log').read_text()
reproduced=r.returncode==1 and '1 failed, 1 passed' in s and 'prior received and waived totals must survive partial payroll' in s
report=dict(status='REPRODUCED'if reproduced else'PREPARATION_NOT_CONFIRMED',scope='UNMODIFIED_API_PARTIAL_PAYROLL_HISTORY_HTTP_BASELINE',image=image,exit_code=r.returncode,temporary_resources_cleaned=True,formal_and_native_demo_not_involved=True,not_full_regression=True,log_sha256=hashlib.sha256((p/'baseline.log').read_bytes()).hexdigest())
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
