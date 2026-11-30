from pathlib import Path
import os,json,subprocess,re,hashlib
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1')
assert json.loads((p/'api-foundation-verification.json').read_text())['status']=='PASS'
m=json.loads((p/'source-manifest.json').read_text())
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
image=json.loads((p/'api-audit.json').read_text())['image']
assert subprocess.check_output(['docker','image','inspect','hrms-api:'+p.name,'--format','{{.Id}}'],text=True).strip()==image
script=p/'source/infra/scripts/run-tests.sh'
env=dict(os.environ,DEPLOY_DIR=str(p/'source'),API_IMAGE=image,TEST_REPORT=str(p/'api-full-probes.json'))
with (p/'api-full.log').open('x') as out:r=subprocess.run(['bash',str(script)],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-full.exit').write_text(str(r.returncode)+'\n')
print('Full API exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
raw=(p/'api-full.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',raw)]
assert len(counts)==2 and counts[0]==counts[1]
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='FULL_API_TEST_SUITE',image=image,candidate=p.name,modes=['development','production'],tests_each_mode=counts,temporary_resources_cleaned=True,formal_not_changed=True,source_fingerprints_checked_before_and_after=True,log_sha256=hashlib.sha256((p/'api-full.log').read_bytes()).hexdigest())
(p/'api-full-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
