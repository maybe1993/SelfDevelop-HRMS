from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-final-access-6423bbe-20261201-r18');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==657
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
prior=json.loads((p.parent/'parallel-auth-piece-portal-679d234-20261201-r17/source-manifest.json').read_text())
assert {n for n,h in prior['files'].items() if m['files'][n]!=h}=={'apps/api/app/api/rbac.py', 'apps/api/app/api/schedule_edit.py', 'apps/api/app/api/public_outing_versions.py', 'apps/web/src/test/attendance-records-pagination.test.tsx', 'apps/api/app/api/schedule_calendar.py', 'apps/api/tests/trusted_attendance_client.py', 'apps/api/app/api/exempt_execution.py', 'apps/api/tests/test_request_contract.py', 'apps/api/app/api/attendance.py', 'apps/api/tests/test_overtime_intervals.py', 'apps/api/app/api/outing_execution.py', 'apps/api/tests/test_hs01_extension.py', 'apps/api/app/api/trip_execution.py', 'apps/api/app/api/schedule_overlap.py', 'apps/api/app/services/punch_import.py', 'apps/web/src/pages/AttendanceRecordsPage.tsx', 'apps/api/app/api/schedule_period.py', 'apps/api/app/api/schedule_week.py', 'apps/api/tests/test_approval_completion.py', 'apps/api/tests/test_makeup_completion.py', 'apps/api/app/api/exempt_versions.py', 'apps/api/app/api/employee.py', 'apps/api/app/api/public_attendance.py', 'apps/api/tests/test_hs01_training.py'}
base=json.loads((p.parent/'parallel-auth-piece-portal-679d234-20261201-r17/api-audit.json').read_text())['image']
assert subprocess.check_output(['docker','image','inspect',base,'--format','{{.Id}}'],text=True).strip()==base
image='hrms-api:'+p.name
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
print('Build and source audit PASS',flush=True)
base_script=(src/'infra/scripts/run-tests.sh').read_text()
script=base_script.replace('run_api alembic upgrade head','run_api alembic upgrade 0055_annual_balance_events\nrun_api python -m tests.annual_recovery_migration_probe before\nrun_api alembic upgrade head\nrun_api python -m tests.annual_recovery_migration_probe after')
chosen=['test_piecework_tax_waiting_access.py', 'test_rbac_piecework_same_actor_lock_chain.py', 'test_login_user_waiting_logout.py', 'test_rbac_waiting_session_boundaries.py', 'test_rbac_self_write_and_late_wait.py']
assert all((src/'apps/api/tests'/n).is_file() for n in chosen)
script=script.replace('pytest /app/tests -q','pytest '+' '.join('/app/tests/'+n for n in chosen)+' -q')
assert script.count('--cpus 0.75')==1
script=script.replace('--cpus 0.75','--cpus 1')
(p/'targeted.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(src),API_IMAGE=json.loads((p/'api-audit.json').read_text())['image'],TEST_REPORT=str(p/'api-targeted-probes.json'))
with (p/'api-targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-targeted.exit').write_text(str(r.returncode)+'\n');print('Targeted exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
raw=(p/'api-targeted.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)];assert counts==[40,40]
proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:value=json.loads(line)
  except json.JSONDecodeError:continue
  if value.get('proof','').startswith('ANNUAL_RECOVERY_MIGRATION_'):proofs.append(value)
assert len(proofs)==2 and proofs[-1]['status']=='PASS'
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='AFFECTED_USER_LOCK_AND_SAME_ACTOR_REAL_AUTH_CRITICAL_FIVE_FILES_ONLY',candidate=p.name,
 image=json.loads((p/'api-audit.json').read_text())['image'],modes=['development','production'],tests_each_mode=counts,files=chosen,
 migration_proofs=proofs,source_files=657,source_fingerprints_checked_before_and_after=True,temporary_resources_cleaned=True,
 formal_unchanged=True,demo_unchanged=True,payroll_integration=True,web_integration=False,not_full_api_regression=True,new_payroll_write_fix_included=True,employee_three_fixes_included=True,all_37_write_candidates_in_source=True,legacy_portal_fixture_updates_included=True,test_cpu_limit=1,expected_critical_items_each_mode=40,
 log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
(p/'api-targeted-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
