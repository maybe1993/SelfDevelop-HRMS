import os,json,re,hashlib,subprocess
from pathlib import Path
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-payroll-check-c32c445-20261201-r38-fixture')
original=p.parent/'parallel-payroll-check-c32c445-20261201-r38'
src=original/'source'
m=json.loads((original/'source-manifest.json').read_bytes())
assert all(hashlib.sha256((src/n).read_bytes()).hexdigest()==h for n,h in m['files'].items())
import shutil
stage=p/'checked-tests'
(stage/'apps/api').mkdir(parents=True)
shutil.copytree(src/'apps/api/tests',stage/'apps/api/tests')
name='test_payroll_document_row_scope.py'
assert hashlib.sha256((p/name).read_bytes()).hexdigest()=='e7d39c0204b97821c91fb60bd9d359a170b1771f6e5476e4c487727a7bb4d7e4'
shutil.copyfile(p/name,stage/'apps/api/tests'/name)
for f in (stage/'apps/api/tests').rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
base_script=(src/'infra/scripts/run-tests.sh').read_text()
script=base_script.replace('run_api alembic upgrade head','run_api alembic upgrade 0055_annual_balance_events\nrun_api python -m tests.annual_recovery_migration_probe before\nrun_api alembic upgrade 0056_annual_recovery\nrun_api python -m tests.annual_recovery_migration_probe after\nrun_api python -m tests.legacy_payroll_migration_probe before\nrun_api alembic upgrade 0057_legacy_payroll_sources\nrun_api python -m tests.legacy_payroll_migration_probe after\ndocker exec "$pg" createdb -U isolated -T isolated isolated_review_copy\nrun_api env HRMS_OPENING_MIGRATION_COPY=0057-to-0058 DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated_review_copy python -m tests.diagnostics.annual_opening_reviews_migration_probe\nrun_api alembic upgrade head')
chosen=['test_payroll_document_scope.py','test_payroll_document_row_scope.py', 'test_payroll_document_reader.py', 'test_payroll_source_document_custody.py']
assert all((src/'apps/api/tests'/n).is_file() for n in chosen)
script=script.replace('pytest /app/tests -q','pytest -vs '+' '.join('/app/tests/'+n for n in chosen))
assert 'API_TEST_CPUS' in script
(p/'targeted.sh').write_text(script)
env=dict(os.environ,API_TEST_CPUS='1',DEPLOY_DIR=str(stage),API_IMAGE=json.loads((original/'api-audit.json').read_text())['image'],TEST_REPORT=str(p/'api-targeted-probes.json'))
with (p/'api-targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-targeted.exit').write_text(str(r.returncode)+'\n');print('Targeted exit',r.returncode,flush=True)
if r.returncode:
 raw=(p/'api-targeted.log').read_text(errors='replace')
 failed=re.findall(r'(?m)^(FAILED|ERROR) (tests/[a-zA-Z_0-9/]+\.py::[a-zA-Z_0-9.\[\]-]+)',raw)
 report=dict(status='NEEDS_REVIEW',scope='PAYROLL_DOCUMENT_ROW_AND_FIELD_SCOPE',candidate=p.name,affected_cases=failed,
   summary_counts=re.findall(r'(\d+) (passed|failed|errors?)\b',raw),log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
 (p/'failure-summary.json').write_text(json.dumps(report,indent=2)+'\n')
 raise SystemExit(r.returncode)
raw=(p/'api-targeted.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)];assert counts==[86,86] and not re.search(r'\d+ skipped',raw)
proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:value=json.loads(line)
  except json.JSONDecodeError:continue
  if value.get('proof','').startswith(('ANNUAL_RECOVERY_MIGRATION_','LEGACY_PAYROLL_MIGRATION_')) or value.get('new_revision')=='0058_annual_opening_reviews':proofs.append(value)
assert len(proofs)==5 and all(proofs[n]['status']=='PASS' for n in [1,3,4])
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='PAYROLL_DOCUMENT_ROW_AND_FIELD_SCOPE',candidate=p.name,
 image=json.loads((original/'api-audit.json').read_bytes())['image'],modes=['development','production'],tests_each_mode=counts,
 extra_test_revision="79b4ab2",extra_test_sha256="e7d39c0204b97821c91fb60bd9d359a170b1771f6e5476e4c487727a7bb4d7e4",files=chosen,migration_proofs=proofs,source_files=len(m['files']),source_fingerprints_checked_before_and_after=True,
 temporary_resources_cleaned=True,not_full_regression=True,source_revision=m['revision'],log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
(p/'api-targeted-verification.json').write_text(json.dumps(report,indent=2)+'\n')
