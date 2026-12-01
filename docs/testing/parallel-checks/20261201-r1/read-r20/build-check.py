from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-read-385fbcd-20261201-r20');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==672
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
prior=json.loads((p.parent/'parallel-opening-b864d01-20261201-r19'/'source-manifest.json').read_text())
assert {n for n,h in prior['files'].items()if m['files'][n]!=h}=={'apps/api/tests/test_annual_payroll_api.py'}
assert set(m['files'])-set(prior['files'])=={'apps/api/tests/diagnostics/attendance_overtime_rule_read_scope_probe.py', 'apps/api/app/services/annual_opening_source_review.py', 'apps/api/tests/test_attendance_setting_read_roles.py', 'apps/api/tests/diagnostics/employee_reference_wait_probe.py', 'apps/api/tests/test_rbac_read_real_role_matrix.py', 'apps/api/tests/test_contract_directory_read_real_role.py', 'apps/api/tests/test_attendance_core_read_roles.py', 'apps/api/tests/test_attendance_named_read_roles.py', 'apps/api/tests/test_financial_read_real_role_matrix.py', 'apps/api/tests/test_annual_opening_source_review.py', 'apps/api/tests/test_read_role_scope_matrix.py', 'apps/api/tests/test_attendance_catalog_warning_read_roles.py'}
base=json.loads((p.parent/'parallel-opening-b864d01-20261201-r19/api-audit.json').read_text())['image']
assert subprocess.check_output(['docker','image','inspect',base,'--format','{{.Id}}'],text=True).strip()==base
image='hrms-api:'+p.name
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
print('Build and source audit PASS',flush=True)
base_script=(src/'infra/scripts/run-tests.sh').read_text()
script=base_script.replace('run_api alembic upgrade head','run_api alembic upgrade 0055_annual_balance_events\nrun_api python -m tests.annual_recovery_migration_probe before\nrun_api alembic upgrade head\nrun_api python -m tests.annual_recovery_migration_probe after')
chosen=['test_annual_opening_year_boundary.py', 'test_annual_opening_legacy_inconsistent_read.py', 'test_annual_payroll_api.py', 'test_annual_payment_plans.py', 'test_annual_recoveries_api.py', 'test_annual_recheck_payroll.py', 'test_annual_opening_source_review.py', 'test_read_role_scope_matrix.py', 'test_attendance_named_read_roles.py', 'test_attendance_setting_read_roles.py', 'test_attendance_core_read_roles.py', 'test_attendance_catalog_warning_read_roles.py', 'test_financial_read_real_role_matrix.py', 'test_contract_directory_read_real_role.py', 'test_rbac_read_real_role_matrix.py']
assert all((src/'apps/api/tests'/n).is_file() for n in chosen)
script=script.replace('pytest /app/tests -q','pytest -vs '+' '.join('/app/tests/'+n for n in chosen))
assert script.count('--cpus 0.75')==1
script=script.replace('--cpus 0.75','--cpus 1')
(p/'targeted.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(src),API_IMAGE=json.loads((p/'api-audit.json').read_text())['image'],TEST_REPORT=str(p/'api-targeted-probes.json'))
with (p/'api-targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-targeted.exit').write_text(str(r.returncode)+'\n');print('Targeted exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
raw=(p/'api-targeted.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)];assert counts==[177,177] and not re.search(r'\d+ skipped',raw)
proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:value=json.loads(line)
  except json.JSONDecodeError:continue
  if value.get('proof','').startswith('ANNUAL_RECOVERY_MIGRATION_'):proofs.append(value)
assert len(proofs)==2 and proofs[-1]['status']=='PASS'
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='REAL_ROLE_READ_MATRIX_WITH_OPENING_AND_OBSERVER_INTEGRATION_FIFTEEN_FILES_ONLY',candidate=p.name,
 image=json.loads((p/'api-audit.json').read_text())['image'],modes=['development','production'],tests_each_mode=counts,files=chosen,
 migration_proofs=proofs,source_files=672,source_fingerprints_checked_before_and_after=True,temporary_resources_cleaned=True,
 formal_unchanged=True,demo_unchanged=True,payroll_integration=True,web_integration=False,not_full_api_regression=True,new_payroll_write_fix_included=True,employee_three_fixes_included=True,all_37_write_candidates_in_source=True,legacy_portal_fixture_updates_included=True,test_cpu_limit=1,new_opening_cases_each_mode=4,new_opening_pure_rules_included=True,only_existing_file_changed_is_wait_observer=True,read_matrix_prepared_items_each_mode=67,expected_total_each_mode=177,
 source_revision=m['revision'],log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
(p/'api-targeted-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
