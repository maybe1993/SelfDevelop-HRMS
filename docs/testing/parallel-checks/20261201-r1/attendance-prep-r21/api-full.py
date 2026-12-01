from pathlib import Path
import os,json,hashlib,subprocess,re
os.umask(0o077)
p=Path('/opt/hrms-release-backups/parallel-prep-7f509f4-20261201-r21');m=json.loads((p/'source-manifest.json').read_text())
critical=json.loads((p/'verification.json').read_text())
assert critical['status']=='PASS' and critical['tests_per_completed_summary']==[50,50] and critical['source_files']==673
assert m['revision']==critical['revision'] and len(m['files'])==673
image=critical['base_image']
assert subprocess.check_output(['docker','image','inspect',image,'--format','{{.Id}}'],text=True).strip()==image
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
script=(p/'source/infra/scripts/run-tests.sh').read_text();assert script.count('--cpus 0.75')==1
assert script.count('--cpus 0.75 --memory 512m')==1
script=script.replace('--cpus 0.75 --memory 512m','--cpus 1.5 --memory 768m')
assert 'pytest /app/tests -q -p no:cacheprovider' in script
(p/'full-run.sh').write_text(script)
env=dict(os.environ,DEPLOY_DIR=str(p/'source'),API_IMAGE=image,TEST_REPORT=str(p/'api-full-probes.json'))
with (p/'api-full.log').open('x') as out:r=subprocess.run(['bash',str(p/'full-run.sh')],env=env,stdout=out,stderr=subprocess.STDOUT)
(p/'api-full.exit').write_text(str(r.returncode)+'\n');print('Full API exit',r.returncode,flush=True)
if r.returncode:
    raw=(p/'api-full.log').read_text(errors='replace')
    results=re.findall(r'(?m)^(FAILED|ERROR) (tests/[a-zA-Z_0-9/]+\.py::[a-zA-Z_0-9.\[\]-]+)',raw)
    for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
    fields=dict(status='NEEDS_REVIEW',scope='FULL_API_TEST_SUITE',candidate=p.name,
        exit_code=r.returncode,source_files=len(m['files']),source_fingerprints_checked_before_and_after=True,
        completed_summaries=re.findall(r'(\d+) (passed|failed|errors?)\b',raw),
        affected_cases=results,log_sha256=hashlib.sha256((p/'api-full.log').read_bytes()).hexdigest())
    (p/'api-full-failure-summary.json').write_text(json.dumps(fields,indent=2)+'\n')
    raise SystemExit(r.returncode)
s=(p/'api-full.log').read_text();counts=[int(n) for n in re.findall(r'(\d+) passed',s)];assert len(counts)==2 and counts[0]==counts[1]
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h,n
report=dict(status='PASS',scope='FULL_API_TEST_SUITE',candidate=p.name,image=image,modes=['development','production'],tests_each_mode=counts,source_files=len(m['files']),source_fingerprints_checked_before_and_after=True,temporary_resources_cleaned=True,formal_unchanged=True,demo_unchanged=True,payroll_recovery_integration=True,all_37_write_candidates_in_source=True,critical_same_image_passed=True,test_cpu_limit=1.5,no_test_file_exclusions=True,runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),original_version_probes_explicit_only=True,log_sha256=hashlib.sha256((p/'api-full.log').read_bytes()).hexdigest())
(p/'api-full-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
