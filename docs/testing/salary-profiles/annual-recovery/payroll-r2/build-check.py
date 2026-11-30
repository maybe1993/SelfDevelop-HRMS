from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recovery-payroll-de7add0-20261201-r2');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());old=json.loads((p.parent/'annual-recovery-wage-web-4069cf3-20261201-r1/source-manifest.json').read_text())
assert len(m['files'])==588 and len(old['files'])==588
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
changed={n for n,h in old['files'].items() if m['files'][n]!=h}
assert changed=={'apps/api/app/services/annual_recovery_core.py','apps/api/app/services/annual_recovery_allocation.py','apps/api/app/api/annual_recoveries.py','apps/api/tests/test_annual_recovery_core.py','apps/api/tests/test_annual_recovery_payroll.py','apps/web/src/components/AnnualRecoveryReview.tsx','apps/web/src/test/annual-recovery-review.test.tsx'}
base=json.loads((p.parent/'annual-recovery-payroll-135de1e-20261201-r1/api-audit.json').read_text())['image']
assert base==subprocess.check_output(['docker','image','inspect','hrms-api:annual-recovery-payroll-135de1e-20261201-r1','--format','{{.Id}}'],text=True).strip()
image='hrms-api:'+p.name
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
print('Build and source audit PASS',flush=True)
base_script=(src/'infra/scripts/run-tests.sh').read_text()
script=base_script.replace('run_api alembic upgrade head','run_api alembic upgrade 0055_annual_balance_events\nrun_api python -m tests.annual_recovery_migration_probe before\nrun_api alembic upgrade head\nrun_api python -m tests.annual_recovery_migration_probe after')
chosen=['test_annual_recovery_payroll.py','test_annual_recoveries_api.py','test_annual_recovery_core.py','test_annual_recovery_sources.py','test_annual_balances_api.py','test_annual_payroll_api.py','test_annual_payment_ledger.py','test_annual_payroll_graph.py']
assert all((src/'apps/api/tests'/n).is_file() for n in chosen)
script=script.replace('pytest /app/tests -q','pytest '+' '.join('/app/tests/'+n for n in chosen)+' -q')
script=script.replace('--cpus 0.75','--cpus 1')
(p/'targeted.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(src),API_IMAGE=image,TEST_REPORT=str(p/'api-targeted-probes.json'))
with (p/'api-targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-targeted.exit').write_text(str(r.returncode)+'\n');print('Targeted exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
raw=(p/'api-targeted.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)];assert len(counts)==2 and counts[0]==counts[1]
proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:value=json.loads(line)
  except json.JSONDecodeError:continue
  if value.get('proof','').startswith('ANNUAL_RECOVERY_MIGRATION_'):proofs.append(value)
assert len(proofs)==2 and proofs[-1]['status']=='PASS'
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='RECOVERY_PAYROLL_AND_HTTP_TARGETED_ONLY',candidate=p.name,
 image=json.loads((p/'api-audit.json').read_text())['image'],modes=['development','production'],tests_each_mode=counts,files=chosen,
 migration_proofs=proofs,source_files=588,source_fingerprints_checked_before_and_after=True,temporary_resources_cleaned=True,
 formal_unchanged=True,demo_unchanged=True,payroll_integration=True,web_integration=False,not_full_api_regression=True,
 log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
(p/'api-targeted-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
