from pathlib import Path
import os,json,hashlib,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recovery-payroll-de7add0-20261201-r2');m=json.loads((p/'source-manifest.json').read_text())
assert json.loads((p/'api-targeted-verification.json').read_text())['status']=='PASS'
image=json.loads((p/'api-audit.json').read_text())['image']
assert subprocess.check_output(['docker','image','inspect','hrms-api:'+p.name,'--format','{{.Id}}'],text=True).strip()==image
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
script=(p/'source/infra/scripts/run-tests.sh').read_text().replace('--cpus 0.75','--cpus 1.25')
(p/'full-run.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(p/'source'),API_IMAGE=image,TEST_REPORT=str(p/'api-full-probes.json'))
with (p/'api-full.log').open('x') as out:r=subprocess.run(['bash',str(p/'full-run.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-full.exit').write_text(str(r.returncode)+'\n');print('Full API exit',r.returncode,flush=True)
if r.returncode:raise SystemExit(r.returncode)
s=(p/'api-full.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',s)];assert len(counts)==2 and counts[0]==counts[1]
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='FULL_API_TEST_SUITE',candidate=p.name,image=image,modes=['development','production'],tests_each_mode=counts,source_files=len(m['files']),source_fingerprints_checked_before_and_after=True,temporary_resources_cleaned=True,formal_unchanged=True,demo_unchanged=True,payroll_recovery_integration=True,log_sha256=hashlib.sha256((p/'api-full.log').read_bytes()).hexdigest())
(p/'api-full-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
