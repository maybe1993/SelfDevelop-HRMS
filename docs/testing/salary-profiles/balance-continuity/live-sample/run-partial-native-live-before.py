from pathlib import Path
import subprocess,json,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');old=p.parent/'annual-balance-api-4785fcd-20261130-r4';out=p/'live-partial-before';out.mkdir(mode=0o700)
assert subprocess.check_output(['docker','inspect','mk-select-demo-api','--format','{{.Image}}'],text=True).strip()=='sha256:a21bd8b5605e11581ec21551d95470f23c4a7fd1d5b6b6999aa97ba8c4d7c0d9'
cred=json.loads((p.parent/'closing-form-59be558-20261129-r3/demo-login.private.json').read_text());baseline=json.loads((old/'native-preparation-r2/before-row-fingerprints.json').read_text())
source='ADMIN_PASSWORD='+repr(cred['admin'])+'\nBASELINE='+repr(baseline)+'\n'+(p/'partial-native-live-before.py').read_text()
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=source,text=True,capture_output=True)
subprocess.run(['docker','cp','mk-select-demo-api:/tmp/partial-native-live-before/.',str(out)],check=True,capture_output=True)
if r.returncode:(out/'error.private.log').write_text(r.stderr);print(json.dumps(dict(status='FAIL',scope='LIVE_SYNTHETIC_FIXTURE_PREPARATION_ONLY')));raise SystemExit(1)
print(json.dumps(json.loads(r.stdout)))
