from pathlib import Path
import subprocess,json,re,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/employment-date-baseline-20261130-r1');p.mkdir(mode=0o700,exist_ok=True)
image='sha256:ce416141b5565149160250122b0f8bd33763d058569cea22fa336849ee11ca4a'
cmd=['docker','run','--rm','--network','none','--read-only','--tmpfs','/tmp:rw,mode=1777','--cpus','.5','--memory','512m','--mount','type=bind,src='+str(p/'test_employment_calendar_boundaries.py')+',dst=/probe/test_employment_calendar_boundaries.py,readonly',image,'python','-m','pytest','/probe/test_employment_calendar_boundaries.py','--confcutdir=/probe','-q','-p','no:cacheprovider']
with(p/'baseline.log').open('x')as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
(p/'baseline.exit').write_text(str(r.returncode)+'\n');s=(p/'baseline.log').read_text()
report=dict(status='REPRODUCED' if r.returncode==1 and '3 failed, 2 passed' in s else 'PREPARATION_NOT_CONFIRMED',scope='UNMODIFIED_API_PURE_EMPLOYMENT_CALENDAR_COUNTEREXAMPLES',image=image,exit_code=r.returncode,expected_failures=3,controls=2,no_database_or_network=True,formal_not_changed=True)
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
