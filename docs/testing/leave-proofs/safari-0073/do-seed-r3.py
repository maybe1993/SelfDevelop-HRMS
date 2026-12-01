import hashlib,json,os,secrets,subprocess as sp
from pathlib import Path
root=Path('/opt/hrms-release-backups')
p=root/'demo-proof-0073-safari-20261202-r1'
tools=root/'demo-proof-0073-tools-20261202-r1'
os.umask(0o077)
state=json.loads((p/'state.private.json').read_text())
assert state['phase']=='ACTIVE' and state['target_revision']=='0073_leave_proof_original'
api=state['candidate_ids']['api']
def actual(*args):
    return sp.check_output(['docker','inspect','--format',args[0],api],text=True).strip()
assert actual('{{index .Config.Labels "io.hrms.demo-switch"}}')==state['key']
assert actual('{{.Image}}')==state['api_image'] and actual('{{.Name}}')=='/'+state['api']
sample=tools/'sample.private.json'
if not sample.exists():
    with sample.open('x') as f:
        json.dump(dict(username='safari_proof_sample',password=secrets.token_urlsafe(28)+'b6!'),f)
credentials={}
for name in ('reviewer','sample'):
    secret=tools/(name+'.private.json')
    assert (secret.stat().st_mode&0o777)==0o600 and not secret.is_symlink()
    credentials[name]=json.loads(secret.read_text())
def go(filename,doc,inputs):
    report=p/doc
    if report.exists():
        return json.loads(report.read_text())
    script=(tools/filename).read_text()
    with (p/(filename+'.private.log')).open('ab') as log:
        got=sp.run(['docker','exec','-i',api,'python','-c',script],input=json.dumps(inputs).encode(),
                   stdout=sp.PIPE,stderr=log,timeout=120)
    if got.returncode:
        raise SystemExit(filename+' failed')
    result=json.loads(got.stdout)
    assert result['status']=='PASS'
    with report.open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    return result
seed=go('seed-r2.py','synthetic-seed.json',credentials)
pending=go('pending-r2.py','synthetic-pending.json',{**credentials,'day':seed['days'][-1]})
print(json.dumps(dict(seed=seed,pending=pending),ensure_ascii=False))
