from pathlib import Path
import os,json,hashlib,subprocess,re
os.umask(0o077)
base=Path('/opt/hrms-release-backups/annual-recovery-sources-ea7cd26-20261130-r2')
p=Path('/opt/hrms-release-backups/annual-recovery-sources-ea7cd26-20261130-r3');p.mkdir(mode=0o700)
m=json.loads((base/'source-manifest.json').read_text());image=json.loads((base/'api-audit.json').read_text())['image']
assert len(m['files'])==576
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h,n
names=['test_annual_recovery_core.py','test_annual_recovery_sources.py'];counts=[]
for mode in ['development','production']:
 cmd=['docker','run','--rm','--pull=never','--network','none','--read-only','--cpus','.5','--memory','512m','--pids-limit','64','--tmpfs','/tmp:rw,nosuid,size=64m','-e','APP_ENV='+mode,'-e','PYTHONDONTWRITEBYTECODE=1','-e','PYTHONPATH=/app']
 for name in names:cmd+=['-v',str(base/'source/apps/api/tests'/name)+':/probe/'+name+':ro']
 cmd+=['--entrypoint','python',image,'-m','pytest','-q','-p','no:cacheprovider','--confcutdir=/probe']+['/probe/'+name for name in names]
 with (p/(mode+'-pure.log')).open('x') as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
 (p/(mode+'-pure.exit')).write_text(str(r.returncode)+'\n')
 if r.returncode:raise SystemExit(r.returncode)
 matches=re.findall(r'(\d+) passed',(p/(mode+'-pure.log')).read_text());assert len(matches)==1;counts.append(int(matches[0]))
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='PURE_RECOVERY_HISTORY_SOURCES_AND_COMBINED_ALLOCATION_ONLY',candidate=base.name,image=image,tests_each_mode=counts,modes=['development','production'],source_files=576,prior_571_unchanged=True,source_fingerprints_checked_before_and_after=True,network='none',database_used=False,formal_unchanged=True,demo_unchanged=True,api_or_permission_acceptance=False,payroll_integration=False,native_safari_acceptance=False,first_attempt=dict(directory=base.name,status='SETUP_ERROR',exit_code=4,assertions_executed=0,cause='ROOT_ONLY_TEST_DIRECTORY_NOT_READABLE_BY_APPLICATION_USER'),retry='individual_readonly_test_file_mounts')
(p/'pure-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
