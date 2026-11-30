from pathlib import Path
import subprocess,json,hashlib,os,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-balance-review-20261130-r2')
image=json.loads((p.parent/'annual-payroll-98cad7f-20261130-r5/api-audit.json').read_text())['image']
assert image=='sha256:a20c480f1abc3855e83d501f0562586f02d5348bb69323cd93bb1f666941b031'
files=['annual_balance_review.py','test_annual_balance_review.py']
hashes={n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in files}
counts=[];codes=[]
for mode in ['development','production']:
 cmd=['docker','run','--rm','--pull=never','--network','none','--read-only','--tmpfs','/tmp:rw,noexec,nosuid,size=64m','--cpus','.5','--memory','512m','--pids-limit','128','--cap-drop','ALL',
      '--security-opt','no-new-privileges','-e','PYTHONDONTWRITEBYTECODE=1','-e','APP_ENV='+mode,
      '-e','SECRET_KEY=isolated-pure-review-not-a-real-key-0000','-e','CSRF_SECRET=isolated-pure-review-not-a-real-key-1111',
      '-v',str(p/'annual_balance_review.py')+':/app/app/services/annual_balance_review.py:ro',
      '-v',str(p/'test_annual_balance_review.py')+':/verification/test_annual_balance_review.py:ro',
      '--entrypoint','python',image,'-m','pytest','/verification/test_annual_balance_review.py','-q','-p','no:cacheprovider']
 (p/(mode+'-command.json')).write_text(json.dumps(cmd,indent=2)+'\n')
 with (p/(mode+'.log')).open('x') as out:r=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT)
 codes.append(r.returncode);(p/(mode+'.exit')).write_text(str(r.returncode)+'\n')
 text=(p/(mode+'.log')).read_text();found=re.findall(r'(\d+) passed',text);counts.append(int(found[-1]) if found else 0)
 if r.returncode:break
assert hashes=={n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in files}
report=dict(status='PASS' if codes==[0,0] and counts[0]==counts[1] and counts[0]>0 else 'NEEDS-FIX',
 scope='PENDING_DEDUCTION_REVIEW_PURE_CALCULATION_ONLY',modes=['development','production'][:len(codes)],exit_codes=codes,tests_each_mode=counts,
 source_fingerprints=hashes,base_image=image,network_disabled=True,no_database=True,formal_not_changed=True,
 not_http_or_permission_acceptance=True,not_integrated_with_payroll=True)
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS' else 1)
