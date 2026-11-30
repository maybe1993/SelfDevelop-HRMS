from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recheck-plan-4ba292d-20261201-r2');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text())
prior=p.parent/'annual-recheck-core-fb6a459-20261201-r1';old=json.loads((prior/'source-manifest.json').read_text())
assert len(m['files'])==592
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
assert {n for n,h in old['files'].items() if m['files'][n]!=h}=={'apps/api/app/services/annual_recovery_allocation.py'}
base=json.loads((prior/'api-audit.json').read_text())['image']
assert base=='sha256:656e90752121520ebfa51169f2fc12bf49229f7f9faf5ec6aff69a18f455dd62'
image='hrms-api:'+p.name
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','50000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
print('Build and source audit PASS',flush=True)
names=['test_annual_recovery_refund_plan.py','test_annual_recovery_recheck.py','test_annual_recovery_core.py','test_annual_recovery_sources.py'];counts=[]
for mode in ['development','production']:
 cmd=['docker','run','--rm','--pull=never','--network','none','--read-only','--cpus','.5','--memory','512m','--pids-limit','64','--tmpfs','/tmp:rw,nosuid,size=64m','-e','APP_ENV='+mode,'-e','PYTHONDONTWRITEBYTECODE=1','-e','PYTHONPATH=/app']
 for name in names:cmd+=['-v',str(src/'apps/api/tests'/name)+':/probe/'+name+':ro']
 cmd+=['--entrypoint','python',image,'-m','pytest','-q','-p','no:cacheprovider','--confcutdir=/probe']+['/probe/'+name for name in names]
 with (p/(mode+'-pure.log')).open('x') as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
 (p/(mode+'-pure.exit')).write_text(str(r.returncode)+'\n')
 print(mode,'exit',r.returncode,flush=True)
 if r.returncode:raise SystemExit(r.returncode)
 matches=re.findall(r'(\d+) passed',(p/(mode+'-pure.log')).read_text());assert len(matches)==1;counts.append(int(matches[0]))
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='PURE_RECHECK_REFUND_AND_ORIGINAL_DEBT_ALLOCATION_ONLY',candidate=p.name,image=json.loads((p/'api-audit.json').read_text())['image'],tests_each_mode=counts,modes=['development','production'],source_files=len(m['files']),prior_api_inputs_changed_only_shared_allocation=True,source_fingerprints_checked_before_and_after=True,network='none',database_used=False,formal_unchanged=True,demo_unchanged=True,api_or_permission_acceptance=False,payroll_integration=False,native_safari_acceptance=False)
(p/'pure-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
