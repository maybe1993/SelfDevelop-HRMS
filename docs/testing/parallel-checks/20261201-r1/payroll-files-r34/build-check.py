from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-payroll-files-5fb348b-20261201-r34');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());assert len(m['files'])==707
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
prior=json.loads((p.parent/'parallel-opening-review-df0bcfc-20261201-r33'/'source-manifest.json').read_bytes())
assert set(m['files'])-set(prior['files'])=={'apps/api/app/services/payroll_document_reader.py', 'apps/web/package-lock.json', 'apps/api/app/services/payroll_source_documents.py', 'apps/api/constraints.txt', 'apps/api/alembic/versions/0059_payroll_source_documents.py', 'apps/api/app/models/payroll_source_document.py', 'apps/api/tests/test_payroll_source_document_custody.py', 'apps/api/tests/test_payroll_document_reader.py'}
assert {n for n,v in prior['files'].items() if m['files'][n]!=v}=={'apps/web/src/test/annual-native-sources.test.tsx', 'apps/web/src/components/AnnualNativeSources.tsx', 'apps/api/tests/test_annual_opening_native_api.py', 'infra/docker/web.Dockerfile', 'apps/api/app/api/annual_opening_sources.py', 'apps/web/src/api/annual-opening-sources.ts', 'apps/api/requirements.txt', 'apps/api/tests/test_training_enrollment_capacity_transactions.py', 'infra/docker/api.Dockerfile', 'apps/api/app/models/__init__.py'}
base=json.loads((p.parent/'parallel-excel-csv-test-dependencies-20261201'/'verification.json').read_bytes())['image']
assert subprocess.check_output(['docker','image','inspect',base,'--format','{{.Id}}'],text=True).strip()==base
image='hrms-api:'+p.name
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
def normalize(name):
 return re.sub('[-_.]+','-',name).lower()
expected={normalize(k):v for k,v in [line.split('==') for line in (src/'apps/api/constraints.txt').read_text().splitlines() if '==' in line and not line.startswith('#')]}
installed=json.loads(subprocess.check_output(['docker','run','--rm','--pull=never','--network','none','--entrypoint','python',image,'-c',"import json,importlib.metadata as m;print(json.dumps({d.metadata['Name']:d.version for d in m.distributions() if d.metadata['Name'].lower()!='pip'}))"]))
assert expected=={normalize(k):v for k,v in installed.items()} and len(expected)==61
print('Build and source audit PASS',flush=True)
base_script=(src/'infra/scripts/run-tests.sh').read_text()
script=base_script.replace('run_api alembic upgrade head','run_api alembic upgrade 0055_annual_balance_events\nrun_api python -m tests.annual_recovery_migration_probe before\nrun_api alembic upgrade 0056_annual_recovery\nrun_api python -m tests.annual_recovery_migration_probe after\nrun_api python -m tests.legacy_payroll_migration_probe before\nrun_api alembic upgrade 0057_legacy_payroll_sources\nrun_api python -m tests.legacy_payroll_migration_probe after\ndocker exec "$pg" createdb -U isolated -T isolated isolated_review_copy\nrun_api env HRMS_OPENING_MIGRATION_COPY=0057-to-0058 DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated_review_copy python -m tests.diagnostics.annual_opening_reviews_migration_probe\nrun_api alembic upgrade head')
chosen=['test_payroll_document_reader.py','test_payroll_source_document_custody.py']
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
 report=dict(status='NEEDS_REVIEW',scope='EXCEL_CSV_ORIGINAL_BYTES_AND_READER',candidate=p.name,affected_cases=failed,
   summary_counts=re.findall(r'(\d+) (passed|failed|errors?)\b',raw),log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
 (p/'failure-summary.json').write_text(json.dumps(report,indent=2)+'\n')
 raise SystemExit(r.returncode)
raw=(p/'api-targeted.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)];assert counts==[43,43] and not re.search(r'\d+ skipped',raw)
proofs=[]
for line in raw.splitlines():
 if line.startswith('{'):
  try:value=json.loads(line)
  except json.JSONDecodeError:continue
  if value.get('proof','').startswith(('ANNUAL_RECOVERY_MIGRATION_','LEGACY_PAYROLL_MIGRATION_')) or value.get('new_revision')=='0058_annual_opening_reviews':proofs.append(value)
assert len(proofs)==5 and all(proofs[n]['status']=='PASS' for n in [1,3,4])
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='EXCEL_CSV_ORIGINAL_BYTES_AND_READER',candidate=p.name,
 image=json.loads((p/'api-audit.json').read_bytes())['image'],modes=['development','production'],tests_each_mode=counts,
 files=chosen,migration_proofs=proofs,source_files=len(m['files']),source_fingerprints_checked_before_and_after=True,
 temporary_resources_cleaned=True,not_full_regression=True,source_revision=m['revision'],log_sha256=hashlib.sha256((p/'api-targeted.log').read_bytes()).hexdigest())
(p/'api-targeted-verification.json').write_text(json.dumps(report,indent=2)+'\n')
