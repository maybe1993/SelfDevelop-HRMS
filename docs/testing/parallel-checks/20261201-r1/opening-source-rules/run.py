from pathlib import Path
import json,hashlib,subprocess,re,os
os.umask(0o077)
p=Path(__file__).parent;cfg=json.loads((p/'input.json').read_text());base=p.parent/cfg['base'];m=json.loads((base/'source-manifest.json').read_text())
assert len(m['files'])==660
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h
for n,h in cfg['files'].items():assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h
assert subprocess.check_output(['docker','image','inspect',cfg['image'],'--format','{{.Id}}'],text=True).strip()==cfg['image']
counts=[]
for mode in ['development','production']:
 command=['docker','run','--rm','--pull=never','--network','none','--read-only','--tmpfs','/tmp:rw,noexec,nosuid,size=64m','--cpus','0.5','--memory','512m','--pids-limit','128','--cap-drop','ALL','--security-opt','no-new-privileges','-e','PYTHONDONTWRITEBYTECODE=1','-e','APP_ENV='+mode,'-v',str(p/'annual_opening_source_review.py')+':/app/app/services/annual_opening_source_review.py:ro','-v',str(p/'test_annual_opening_source_review.py')+':/checks/test_annual_opening_source_review.py:ro','--workdir','/app','--entrypoint','python',cfg['image'],'-m','pytest','/checks/test_annual_opening_source_review.py','-q','-p','no:cacheprovider']
 (p/(mode+'-command.json')).write_text(json.dumps(command,indent=2)+'\n')
 with(p/(mode+'.log')).open('x')as out:r=subprocess.run(command,stdout=out,stderr=subprocess.STDOUT)
 (p/(mode+'.exit')).write_text(str(r.returncode)+'\n')
 if r.returncode:raise SystemExit(r.returncode)
 s=(p/(mode+'.log')).read_text();values=[int(n)for n in re.findall(r'(\d+) passed',s)];assert values==[47] and not re.search(r'\d+ skipped',s);counts.extend(values)
for n,h in cfg['files'].items():assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h
report=dict(status='PASS',scope='MONTHLY_OPENING_SOURCE_PURE_RULES_ONLY',image=cfg['image'],modes=['development','production'],tests_each_mode=counts,files=cfg['files'],base_source_files=660,base_sources_unchanged=True,module_and_test_checked_before_and_after=True,no_database_or_network=True,no_api_permission_storage_payroll_or_safari_acceptance=True,original_economic_opening_and_existing_application_unchanged=True,formal_and_demo_unchanged=True,logs_sha256={mode:hashlib.sha256((p/(mode+'.log')).read_bytes()).hexdigest()for mode in ['development','production']})
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
