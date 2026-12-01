from pathlib import Path
import hashlib,json,os,re,shutil,subprocess
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-training-queue-4ed0786-20261201-r2')
prior=p.parent/'parallel-training-capacity-b3334a3-20261201-r32'
m=json.loads((prior/'source-manifest.json').read_bytes())
image=json.loads((prior/'api-audit.json').read_bytes())['image']
name='apps/api/tests/test_training_enrollment_capacity_transactions.py'
def digest(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def audit():
    assert all(digest(prior/'source'/n)==h for n,h in m['files'].items())
audit()
assert digest(p/'capacity.py')==(p/'new-sha256').read_text().strip()
d=p/'source';(d/'apps/api').mkdir(parents=True)
shutil.copytree(prior/'source/apps/api/tests',d/'apps/api/tests')
shutil.copyfile(p/'capacity.py',d/name)
for f in (d/'apps/api/tests').rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
s=(prior/'source/infra/scripts/run-tests.sh').read_text().replace('pytest /app/tests -q','pytest -vs /app/tests/test_training_enrollment_capacity_transactions.py /app/tests/test_employee_training_flow_real_get_matrix.py')
(p/'targeted.sh').write_text(s)
env=dict(os.environ,DEPLOY_DIR=str(d),API_IMAGE=image,TEST_REPORT=str(p/'probes.json'))
with (p/'targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
raw=(p/'targeted.log').read_text(errors='replace');audit()
proofs=[]
for match in re.finditer(r'\{"proof": "TRAINING_LAST_PLACE".*\}',raw):
    x=json.loads(match[0])
    proofs.append(dict(channel=x['second_channel'],direct_waiters=sum(bool(a[2]) for a in x['waiters']),total_waiters=len(x['waiters']),added=x['added_enrollments'],statuses=sorted(x['statuses'])))
ok=r.returncode==0
if ok:assert re.findall(r'(\d+) passed',raw)==['22','22'] and len(proofs)==4 and all(x['total_waiters']==2 and x['added']==1 and x['statuses']==[201,404] for x in proofs)
result=dict(status='PASS' if ok else 'NEEDS_REVIEW',test_exit=r.returncode,scope='TRAINING_ON_R32_IMAGE_WITH_QUEUE_OBSERVER_R2',proofs=proofs,counts=re.findall(r'(\d+) (passed|failed|errors?)\b',raw),original_source_files=len(m['files']),original_sources_unchanged=True,original_image=image,test_sha256=digest(d/name),old_test_sha256=m['files'][name],log_sha256=digest(p/'targeted.log'))
(p/'verification.json').write_text(json.dumps(result,indent=2)+'\n')
raise SystemExit(r.returncode)
