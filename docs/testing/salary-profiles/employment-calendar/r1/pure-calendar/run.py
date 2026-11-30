from pathlib import Path
import subprocess,json,re,os,hashlib
os.umask(0o077)
p=Path('/opt/hrms-release-backups/employment-calendar-04b4fd4-20261130-r1');out=p/'pure-calendar';out.mkdir(mode=0o700)
image=json.loads((p/'api-audit.json').read_text())['image'];m=json.loads((p/'source-manifest.json').read_text());names=['test_employment_dates.py','test_employment_calendar_boundaries.py']
for name in names:
 n='apps/api/tests/'+name;assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==m['files'][n]
counts=[]
for zone in ['UTC','Asia/Shanghai']:
 label=zone.replace('/','-');cmd=['docker','run','--rm','--network','none','--read-only','--tmpfs','/tmp:rw,mode=1777','--cpus','.5','--memory','512m','-e','TZ='+zone]
 for name in names:cmd+=['--mount','type=bind,src='+str(p/'source/apps/api/tests'/name)+',dst=/probe/'+name+',readonly']
 cmd +=[image,'python','-m','pytest','/probe','--confcutdir=/probe','-q','-p','no:cacheprovider']
 with(out/(label+'.log')).open('x')as log:r=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT)
 (out/(label+'.exit')).write_text(str(r.returncode)+'\n');assert r.returncode==0
 s=(out/(label+'.log')).read_text();n=re.findall(r'(\d+) passed',s);assert n==['14'];counts.append(14)
report=dict(status='PASS',scope='PURE_EMPLOYMENT_CALENDAR_BOUNDARIES_ONLY',image=image,process_timezones=['UTC','Asia/Shanghai'],tests_each_timezone=counts,no_database_or_network=True,original_counterexamples_and_controls_pass=True,not_actual_http_or_full_regression=True,formal_not_changed=True)
(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
