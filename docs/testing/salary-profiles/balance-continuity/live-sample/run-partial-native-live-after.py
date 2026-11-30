from pathlib import Path
import subprocess,json,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');before=p/'live-partial-before';old=p.parent/'annual-balance-api-4785fcd-20261130-r4';out=p/'live-partial-after';out.mkdir(mode=0o700)
assert subprocess.check_output(['docker','inspect','mk-select-demo-api','--format','{{.Image}}'],text=True).strip()==json.loads((p/'api-audit.json').read_text())['image']
cred=json.loads((p.parent/'closing-form-59be558-20261129-r3/demo-login.private.json').read_text())
parts=dict(ADMIN_PASSWORD=cred['admin'],BASELINE=json.loads((old/'native-preparation-r2/before-row-fingerprints.json').read_text()),EXISTING_FIXTURE=json.loads((before/'fixture.private.json').read_text()),LOCKED_DETAILS=json.loads((before/'locked-details.private.json').read_text()))
source='\n'.join(k+'='+repr(v)for k,v in parts.items())+'\n'+(p/'partial-native-live-after.py').read_text()
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=source,text=True,capture_output=True)
subprocess.run(['docker','cp','mk-select-demo-api:/tmp/partial-native-live-after/.',str(out)],check=True,capture_output=True)
if r.returncode:(out/'error.private.log').write_text(r.stderr);print(json.dumps(dict(status='FAIL',scope='LIVE_SYNTHETIC_PARTIAL_CROSS_YEAR_CHECK_ONLY')));raise SystemExit(1)
print(json.dumps(json.loads(r.stdout)))
