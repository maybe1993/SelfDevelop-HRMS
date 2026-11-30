from pathlib import Path
import json,re,subprocess,os,hashlib
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-payroll-2c6969d-20261130-r3')
base=(p/'source/infra/scripts/run-tests.sh').read_text()
probe='tests.field_visibility_migration_probe'
script=base.replace('run_api alembic upgrade head',
    'run_api alembic upgrade 0050_piecework_sources\nrun_api python -m '+probe+' before\n'
    'run_api alembic upgrade 0051_role_field_visibility\nrun_api python -m '+probe+' after\nrun_api python -m '+probe+' cleanup\n'
    'run_api python -m tests.annual_plan_migration_probe before\nrun_api alembic upgrade 0052_annual_payment_plans\nrun_api python -m tests.annual_plan_migration_probe after\nrun_api python -m tests.annual_record_migration_probe before\nrun_api alembic upgrade 0053_annual_payroll_records\nrun_api python -m tests.annual_record_migration_probe after\nrun_api python -m tests.annual_opening_migration_probe before\nrun_api alembic upgrade head\nrun_api python -m tests.annual_opening_migration_probe after')
chosen=['test_annual_payroll_graph.py','test_annual_payroll_api.py','test_annual_deduction_components.py','test_payroll_transactions.py','test_absence_payroll_api.py','test_annual_payment_projection.py','test_annual_payment_ledger.py','test_annual_payment_plans.py','test_annual_payment_math_standalone.py','test_salary_profile_history.py','test_salary_profile_waiting_access.py','test_salary_profile_zero_ratio.py','test_payroll_inputs.py','test_payroll_field_visibility.py']
assert all((p/'source/apps/api/tests'/name).is_file() for name in chosen), '测试清单含不存在的文件，未启动业务检查'
script=re.sub(r'run_api pytest [^\n]*','run_api pytest '+ ' '.join('/app/tests/'+n for n in chosen)+' -q -s -p no:cacheprovider',script)
script=script.replace('--cpus 0.5 --memory 512m','--cpus 0.25 --memory 512m').replace('--cpus 0.75','--cpus 0.5')
(p/'api-foundation-checks.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(p/'source'),API_IMAGE='hrms-api:'+p.name,TEST_REPORT=str(p/'api-foundation-probes.json'))
with (p/'api-foundation.log').open('x') as out:
    result=subprocess.run(['bash',str(p/'api-foundation-checks.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-foundation.exit').write_text(str(result.returncode)+'\n')
assert result.returncode==0,'Foundation check failed; preserve log and diagnose on server without exporting sensitive values'
raw=(p/'api-foundation.log').read_text();counts=[int(x) for x in re.findall(r'(\d+) passed',raw)]
assert len(counts)==2 and counts[0]==counts[1] and counts[0]>=8
proofs=[]
for line in raw.splitlines():
    if not line.startswith('{'):continue
    try:value=json.loads(line)
    except json.JSONDecodeError:continue
    if value.get('proof') in {'FIELD_VISIBILITY_BEFORE_MIGRATION','FIELD_VISIBILITY_AFTER_MIGRATION','FIELD_VISIBILITY_PROBE_CLEANED'}:proofs.append(value)
assert len(proofs)==3 and proofs[-1]['status']=='PASS' and proofs[-1]['role_and_user_tables_empty_before_functional_tests']
assert proofs[1]['unchanged_original_fields_except_migration_marker']==105
annual_proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:v=json.loads(line)
  except json.JSONDecodeError:continue
  if v.get('proof','').startswith('ANNUAL_MIGRATION_'):annual_proofs.append(v)
assert len(annual_proofs)==2 and annual_proofs[-1]['status']=='PASS'
record_proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:v=json.loads(line)
  except json.JSONDecodeError:continue
  if v.get('proof','').startswith('ANNUAL_RECORD_MIGRATION_'):record_proofs.append(v)
assert len(record_proofs)==2 and record_proofs[-1]['status']=='PASS'
opening_proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:v=json.loads(line)
  except json.JSONDecodeError:continue
  if v.get('proof','').startswith('ANNUAL_OPENING_MIGRATION_'):opening_proofs.append(v)
assert len(opening_proofs)==2 and opening_proofs[-1]['status']=='PASS'
report=dict(status='PASS',opening_migration_proofs=opening_proofs,record_migration_proofs=record_proofs,annual_migration_proofs=annual_proofs,scope='ANNUAL_PAYROLL_HTTP_CALCULATE_LOCK_ADVANCE_CARRY_VISIBILITY_AND_EXISTING_PAYROLL_TARGETED_ONLY',candidate=p.name,
 image=json.loads((p/'api-audit.json').read_text())['image'],modes=['development','production'],files=chosen,
 tests_each_mode=counts,migration_proofs=proofs,temporary_resources_cleaned=True,formal_not_changed=True,
 not_a_full_api_regression=True,log_sha256=hashlib.sha256((p/'api-foundation.log').read_bytes()).hexdigest())
(p/'api-foundation-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
