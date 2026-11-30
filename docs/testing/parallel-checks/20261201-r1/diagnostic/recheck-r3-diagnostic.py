from pathlib import Path
import os,json,subprocess,re,hashlib
os.umask(0o077)
base=Path('/opt/hrms-release-backups/annual-recheck-api-fe750e6-20261201-r3');p=Path('/opt/hrms-release-backups/annual-recheck-api-fe750e6-20261201-diagnostic-r1');p.mkdir(mode=0o700)
image=json.loads((base/'api-audit.json').read_text())['image']
original=(base/'source/apps/api/tests/test_annual_recheck_payroll.py').read_text()
start=original.index('async def test_changed_salary_can_remove_overpayment')
head=original[:start];tail=original[start:];tail=tail.replace("assert r.status_code==200,r.status_code","assert r.status_code==200,r.json()",1)
modified=p/'test_annual_recheck_payroll.py';modified.write_text(head+tail);modified.chmod(0o644)
script=(base/'source/infra/scripts/run-tests.sh').read_text()
script=script.replace('for mode in development production; do','for mode in development; do')
script=script.replace('pytest /app/tests -q','pytest /app/tests/test_annual_recheck_payroll.py::test_changed_salary_can_remove_overpayment_and_later_normal_annual_payout_keeps_origin_valid -q')
script=script.replace('--entrypoint env',f'-v {modified}:/app/tests/test_annual_recheck_payroll.py:ro \\\n    --entrypoint env')
(p/'diagnostic.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(base/'source'),API_IMAGE=image,TEST_REPORT=str(p/'probes.json'))
with(p/'diagnostic.log').open('x')as out:r=subprocess.run(['bash',str(p/'diagnostic.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'diagnostic.exit').write_text(str(r.returncode)+'\n')
s=(p/'diagnostic.log').read_text();messages=[ln for ln in s.splitlines() if re.match(r'^E\s',ln)]
report=dict(status='REPRODUCED' if r.returncode==1 else 'NEEDS_REVIEW',exit_code=r.returncode,application_image=image,application_source_unchanged=True,only_test_assertion_enriched=True,mode='development',failure_lines=messages,log_sha256=hashlib.sha256(s.encode()).hexdigest(),not_application_pass=True)
(p/'diagnostic-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps(report,ensure_ascii=False))
