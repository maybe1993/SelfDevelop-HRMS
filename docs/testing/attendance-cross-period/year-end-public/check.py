from pathlib import Path
import hashlib,json,os,re,shutil,subprocess
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-attendance-year-8ed303b-20261201')
prior=p.parent/'parallel-payroll-files-5fb348b-20261201-r34'
m=json.loads((prior/'source-manifest.json').read_bytes())
image=json.loads((prior/'api-audit.json').read_bytes())['image']
hashes={'test_public_exempt_cross_month.py': '1053b7b2bd25358ef3b1c20e5f38a84f0e166fe7fb88f2e28804593ff7e9c3f7', 'test_public_dual_exempt_cross_month.py': '83e1f16ace5a1c333b3e0cf517623d9269e93460f0d173682a89b9c0cf19d7b5', 'test_public_exempt_real_login.py': '266918430b2706c25887d3deeb6b7f5aa310af3810f6f90a887fcb4a207097cf'}
def digest(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def audit():
    assert all(digest(prior/'source'/n)==h for n,h in m['files'].items())
audit()
d=p/'source';(d/'apps/api').mkdir(parents=True)
shutil.copytree(prior/'source/apps/api/tests',d/'apps/api/tests')
for name,h in hashes.items():
    assert digest(p/name)==h
    shutil.copyfile(p/name,d/'apps/api/tests'/name)
for f in (d/'apps/api/tests').rglob('*'):f.chmod(0o755 if f.is_dir() else 0o644)
s=(prior/'source/infra/scripts/run-tests.sh').read_text().replace('pytest /app/tests -q','pytest -v /app/tests/test_public_exempt_cross_month.py /app/tests/test_public_dual_exempt_cross_month.py /app/tests/test_public_exempt_real_login.py')
(p/'targeted.sh').write_text(s)
env=dict(os.environ,DEPLOY_DIR=str(d),API_IMAGE=image,TEST_REPORT=str(p/'probes.json'))
with (p/'targeted.log').open('x') as out:r=subprocess.run(['bash',str(p/'targeted.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
raw=(p/'targeted.log').read_text(errors='replace');audit()
counts=re.findall(r'(\d+) passed',raw)
year=len(re.findall(r'\[year-end\] PASSED',raw))
ok=r.returncode==0 and counts==['4','4'] and year==2
report=dict(status='PASS' if ok else 'NEEDS_REVIEW',scope='PUBLIC_EXEMPT_YEAR_END_ON_R34',test_exit=r.returncode,pass_counts=counts,year_end_passes=year,old_source_files=len(m['files']),original_image=image,extra_test_hashes=hashes,original_source_unchanged=True,log_sha256=digest(p/'targeted.log'))
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
raise SystemExit(0 if ok else 1)
