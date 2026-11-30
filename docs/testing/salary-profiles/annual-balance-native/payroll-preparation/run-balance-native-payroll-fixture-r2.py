from pathlib import Path
import subprocess,json,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-balance-api-4785fcd-20261130-r4');out=p/'native-payroll-preparation-r2';out.mkdir(mode=0o700)
cred=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text());assert isinstance(cred['admin'],str)
baseline=json.loads((p/'native-preparation-r2/before-row-fingerprints.json').read_text())
existing=json.loads((p/'native-payroll-preparation/fixture.private.json').read_text())
source='EXISTING_FIXTURE='+repr(existing)+'\n'+'ADMIN_PASSWORD='+repr(cred['admin'])+'\nBASELINE='+repr(baseline)+'\n'+(p/'native-payroll-fixture-r2.py').read_text()
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=source,text=True,capture_output=True)
subprocess.run(['docker','cp','mk-select-demo-api:/tmp/balance-native-payroll-fixture-r2/.',str(out)],check=True,capture_output=True)
if r.returncode:
 (out/'error.private.log').write_text(r.stderr);print(json.dumps(dict(status='FAIL',scope='SYNTHETIC_FIXTURE_PREPARATION_ONLY',not_native_acceptance=True)));raise SystemExit(1)
print(json.dumps(json.loads(r.stdout)))
