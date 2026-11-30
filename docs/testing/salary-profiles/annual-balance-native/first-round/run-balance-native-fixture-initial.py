from pathlib import Path
import json,subprocess,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-balance-api-4785fcd-20261130-r4');out=p/'native-fixture-initial';out.mkdir(mode=0o700)
cred=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text())
password=cred['admin'];assert isinstance(password,str)
baseline=json.loads((p/'native-preparation-r2/before-row-fingerprints.json').read_text())
source='ADMIN_PASSWORD='+repr(password)+'\nBASELINE='+repr(baseline)+'\n'+(p/'balance-native-fixture-initial.py').read_text()
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=source,text=True,capture_output=True)
if r.returncode:
 (out/'error.private.log').write_text(r.stderr);raise RuntimeError('隔离资料准备未完成，请保留现场核对，不重复创建')
data=json.loads(r.stdout);assert data['status']=='PASS'
subprocess.run(['docker','cp','mk-select-demo-api:/tmp/balance-native-fixture-initial/.',str(out)],check=True,capture_output=True)
print(json.dumps(data))
