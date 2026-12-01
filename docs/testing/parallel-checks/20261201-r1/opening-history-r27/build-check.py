from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-rule-role-c122c4b-20261201-r27');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==693
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
prior=json.loads((p.parent/'parallel-rule-role-bee107e-20261201-r22'/'source-manifest.json').read_text())
assert {n for n,h in prior['files'].items() if m['files'][n]!=h}=={'apps/web/src/test/settings-write-permission.test.tsx', 'apps/api/app/models/__init__.py', 'apps/web/src/components/AppShell.tsx', 'apps/web/src/test/rule-versions.test.tsx', 'apps/web/src/test/schedule-employee-candidates.test.tsx', 'infra/scripts/run-tests.sh', 'apps/web/src/test/attendance-access.test.tsx', 'apps/api/app/models/annual_payment.py', 'apps/web/src/test/company-attendance-scope.test.tsx', 'apps/api/app/main.py', 'apps/web/src/utils/user-text.ts', 'apps/web/src/pages/OvertimeRulePage.tsx', 'apps/web/src/components/AttendanceAccess.tsx', 'apps/web/src/api/scheduling.ts', 'apps/web/src/components/RuleVersionPanel.tsx', 'apps/api/app/api/attendance_schedule.py', 'apps/web/src/test/attendanceTestRender.tsx'}
assert set(m['files'])-set(prior['files'])=={'apps/api/tests/diagnostics/annual_opening_reviews_migration_probe.py', 'apps/web/src/test/overtime-rule-management.test.tsx', 'apps/api/tests/test_legacy_payroll_sources.py', 'apps/api/tests/test_annual_opening_source_adapter.py', 'infra/scripts/verify-check-archive.py', 'apps/api/tests/legacy_payroll_migration_probe.py', 'apps/api/app/api/annual_opening_sources.py', 'apps/api/tests/test_annual_opening_native_sources.py', 'apps/api/app/services/annual_opening_source_adapter.py', 'apps/api/app/services/legacy_payroll_sources.py', 'apps/api/app/models/legacy_payroll.py', 'apps/api/alembic/versions/0057_legacy_payroll_sources.py', 'apps/api/app/models/annual_opening_review.py', 'apps/api/alembic/versions/0058_annual_opening_reviews.py', 'apps/api/tests/test_annual_opening_native_api.py', 'apps/api/app/services/annual_opening_native_sources.py', 'apps/api/app/services/annual_opening_review_store.py', 'apps/api/tests/test_annual_opening_review_store.py'}
base=json.loads((p.parent/'parallel-rule-role-bee107e-20261201-r22/api-audit.json').read_text())['image']
assert subprocess.check_output(['docker','image','inspect',base,'--format','{{.Id}}'],text=True).strip()==base
image='hrms-api:'+p.name
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
print('Build and source audit PASS',flush=True)
base_script=(src/'infra/scripts/run-tests.sh').read_text()
script=base_script.replace('run_api alembic upgrade head','run_api alembic upgrade 0055_annual_balance_events\nrun_api python -m tests.annual_recovery_migration_probe before\nrun_api alembic upgrade 0056_annual_recovery\nrun_api python -m tests.annual_recovery_migration_probe after\nrun_api python -m tests.legacy_payroll_migration_probe before\nrun_api alembic upgrade 0057_legacy_payroll_sources\nrun_api python -m tests.legacy_payroll_migration_probe after\ndocker exec "$pg" createdb -U isolated -T isolated isolated_review_copy\nrun_api env HRMS_OPENING_MIGRATION_COPY=0057-to-0058 DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated_review_copy python -m tests.diagnostics.annual_opening_reviews_migration_probe\nrun_api alembic upgrade head')
chosen=['test_legacy_payroll_sources.py','test_annual_opening_review_store.py']
assert all((src/'apps/api/tests'/n).is_file() for n in chosen)
script=script.replace('pytest /app/tests -q','pytest -vs '+' '.join('/app/tests/'+n for n in chosen))
assert script.count('--cpus 0.75')==1
script=script.replace('--cpus 0.75','--cpus 1')
(p/'targeted.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(src),API_IMAGE=json.loads((p/'api-audit.json').read_text())['image'],TEST_REPORT=str(p/'api-targeted-probes.json'))
with (p/'api-targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-targeted.exit').write_text(str(r.returncode)+'\n');print('Targeted exit',r.returncode,flush=True)
if r.returncode:
 raw=(p/'api-targeted.log').read_text(errors='replace')
 failed=re.findall(r'(?m)^(FAILED|ERROR) (tests/[a-zA-Z_0-9/]+\.py::[a-zA-Z_0-9.\[\]-]+)',raw)
 report=dict(status='NEEDS_REVIEW',scope='EXTERNAL_PAYROLL_HISTORY_AND_OPENING_REVIEW',candidate=p.name,affected_cases=failed,
   summary_counts=re.findall(r'(\d+) (passed|failed|errors?)\b',raw),log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
 (p/'failure-summary.json').write_text(json.dumps(report,indent=2)+'\n')
 raise SystemExit(r.returncode)
raw=(p/'api-targeted.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)];assert counts==[53,53] and not re.search(r'\d+ skipped',raw)
proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:value=json.loads(line)
  except json.JSONDecodeError:continue
  if value.get('proof','').startswith(('ANNUAL_RECOVERY_MIGRATION_','LEGACY_PAYROLL_MIGRATION_')) or value.get('new_revision')=='0058_annual_opening_reviews':proofs.append(value)
assert len(proofs)==5 and all(proofs[n]['status']=='PASS' for n in [1,3,4])
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='EXTERNAL_PAYROLL_HISTORY_AND_OPENING_REVIEW',candidate=p.name,
 image=json.loads((p/'api-audit.json').read_bytes())['image'],modes=['development','production'],tests_each_mode=counts,
 files=chosen,migration_proofs=proofs,source_files=len(m['files']),source_fingerprints_checked_before_and_after=True,
 temporary_resources_cleaned=True,not_full_regression=True,source_revision=m['revision'],log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
(p/'api-targeted-verification.json').write_text(json.dumps(report,indent=2)+'\n')
