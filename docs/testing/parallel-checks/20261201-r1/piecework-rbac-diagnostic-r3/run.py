from pathlib import Path
import json,os,subprocess,shutil,re,hashlib,sys
os.umask(0o077)
p=Path(sys.argv[1]);assert p.parent==Path('/opt/hrms-release-backups');p.chmod(0o700)
config=json.loads((p/'input.json').read_text());base=p.parent/config['base'];m=json.loads((base/'source-manifest.json').read_text());image=json.loads((base/'api-audit.json').read_text())['image']
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h,n
source=p/'fixture-source';tests=source/'apps/api/tests';shutil.copytree(base/'source/apps/api/tests',tests)
for f in source.rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
for name,sha in config['tests'].items():
 assert Path(name).name==name and name.endswith('.py') and not(tests/name).exists()
 assert hashlib.sha256((p/name).read_bytes()).hexdigest()==sha
 shutil.copyfile(p/name,tests/name);(tests/name).chmod(0o644)
script=(base/'source/infra/scripts/run-tests.sh').read_text()
selected=config.get('selected',list(config['tests']))
assert selected and set(selected)<=set(config['tests'])
script=script.replace('pytest /app/tests -q','pytest -vs '+' '.join('/app/tests/'+name for name in selected))
if config['modes']==['development']:script=script.replace('for mode in development production; do','for mode in development; do')
script=script.replace('--cpus 0.75','--cpus '+str(config['cpus']));(p/'run.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(source),API_IMAGE=image,TEST_REPORT=str(p/'probes.json'))
with(p/'run.log').open('x')as out:r=subprocess.run(['bash',str(p/'run.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'run.exit').write_text(str(r.returncode)+'\n');s=(p/'run.log').read_text()
for n,h in m['files'].items():assert hashlib.sha256((base/'source'/n).read_bytes()).hexdigest()==h,n
for name,sha in config['tests'].items():assert hashlib.sha256((tests/name).read_bytes()).hexdigest()==sha
cases=dict(re.findall(r'^(tests/[^\s]+\.py::[^\s]+)\s+(PASSED|FAILED|ERROR)',s,re.M));failed=re.findall(r'^FAILED ([^\s]+)',s,re.M);errors=re.findall(r'^ERROR ([^\s]+)',s,re.M)
normal=[v for k,v in cases.items() if '[none' in k]
reproduced=r.returncode==1 and failed and not errors and normal and all(v=='PASSED' for v in normal)
counts=[int(n) for n in re.findall(r'(\d+) passed',s)]
report=dict(status='PASS' if r.returncode==0 else 'REPRODUCED' if reproduced else 'NEEDS_REVIEW',scope=config['scope'],base_candidate=base.name,image=image,runner_exit=r.returncode,modes_requested=config['modes'],tests_each_completed_mode=counts,cases=cases,failed_cases=failed,error_cases=errors,selected_test_files=selected,new_test_fingerprints=config['tests'],existing_source_count=len(m['files']),existing_sources_unchanged=True,application_unchanged=True,formal_unchanged=True,demo_unchanged=True,not_full_or_safari_or_payroll_acceptance=True,log_sha256=hashlib.sha256(s.encode()).hexdigest())
(p/'summary.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
