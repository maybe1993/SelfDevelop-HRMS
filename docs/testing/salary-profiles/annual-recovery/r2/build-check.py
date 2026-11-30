from pathlib import Path
import os,json,hashlib,tarfile,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recovery-sources-ea7cd26-20261130-r2');p.chmod(0o700);src=p/'source';src.mkdir()
with tarfile.open(p/'source.tar.gz') as archive:
 assert all(not Path(n.name).is_absolute() and '..' not in Path(n.name).parts and n.isfile() for n in archive.getmembers())
 archive.extractall(src)
for f in src.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
m=json.loads((p/'source-manifest.json').read_text());old=json.loads((p.parent/'balance-continuity-api-dd9f3fe-20261130-r1/source-manifest.json').read_text())
assert len(m['files'])==576 and len(old['files'])==571
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
assert all(m['files'][n]==h for n,h in old['files'].items())
base='sha256:43c3423fb68f2f282bc37c13347c64f32f37b1179376130644c24a176ab229e6';image='hrms-api:'+p.name
assert subprocess.check_output(['docker','image','inspect','hrms-api:balance-continuity-api-dd9f3fe-20261130-r1','--format','{{.Id}}'],text=True).strip()==base
(p/'frozen-api.Dockerfile').write_text('FROM '+base+'\nCOPY apps/api/app /app/app\nCOPY apps/api/alembic /app/alembic\nCOPY apps/api/alembic.ini /app/alembic.ini\nARG SOURCE_REVISION\nARG SOURCE_MANIFEST_SHA256\nLABEL org.opencontainers.image.revision=$SOURCE_REVISION io.hrms.source-manifest-sha256=$SOURCE_MANIFEST_SHA256\n')
args=['--build-arg','SOURCE_REVISION='+m['revision'],'--build-arg','SOURCE_MANIFEST_SHA256='+hashlib.sha256((p/'source-manifest.json').read_bytes()).hexdigest()]
with (p/'api-build.log').open('x') as out:
 subprocess.run(['docker','build','--network','none','--cpu-period','100000','--cpu-quota','25000','--memory','1g',*args,'-f',str(p/'frozen-api.Dockerfile'),'-t',image,str(src)],check=True,stdout=out,stderr=subprocess.STDOUT)
with (p/'api-audit.json').open('x') as out:subprocess.run(['python3',str(src/'infra/scripts/audit-image.py'),image,str(p/'source-manifest.json'),'api'],check=True,stdout=out)
imageid=json.loads((p/'api-audit.json').read_text())['image'];counts=[]
for mode in ['development','production']:
 log=p/(mode+'-pure.log'); tests=src/'apps/api/tests'
 probe=p/'probe';probe.mkdir(exist_ok=True)
 for name in ['test_annual_recovery_core.py','test_annual_recovery_sources.py']:
  (probe/name).write_bytes((tests/name).read_bytes())
 with log.open('x') as out:
  result=subprocess.run(['docker','run','--rm','--pull=never','--network','none','--read-only','--cpus','.25','--memory','512m','--pids-limit','64','--tmpfs','/tmp:rw,nosuid,size=64m',
   '-e','APP_ENV='+mode,'-e','PYTHONDONTWRITEBYTECODE=1','-e','PYTHONPATH=/app','-v',str(probe)+':/probe:ro','--entrypoint','python',imageid,
   '-m','pytest','-q','-p','no:cacheprovider','--confcutdir=/probe','/probe/test_annual_recovery_core.py','/probe/test_annual_recovery_sources.py'],stdout=out,stderr=subprocess.STDOUT)
 (p/(mode+'-pure.exit')).write_text(str(result.returncode)+'\n')
 if result.returncode:raise SystemExit(result.returncode)
 matches=re.findall(r'(\d+) passed',log.read_text());assert len(matches)==1;counts.append(int(matches[0]))
for n,h in m['files'].items():assert hashlib.sha256((src/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='PURE_RECOVERY_HISTORY_AND_COMBINED_ALLOCATION_ONLY',candidate=p.name,image=imageid,
 tests_each_mode=counts,modes=['development','production'],source_files=len(m['files']),prior_571_unchanged=True,
 source_fingerprints_checked_before_and_after=True,network='none',database_used=False,formal_unchanged=True,demo_unchanged=True,
 api_or_permission_acceptance=False,payroll_integration=False,native_safari_acceptance=False)
(p/'pure-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
