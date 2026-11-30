from pathlib import Path
import subprocess,json,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/employment-calendar-04b4fd4-20261130-r1');old=Path('/opt/hrms-release-backups/annual-balance-api-4785fcd-20261130-r4');out=p/'post-native-proof';out.mkdir(mode=0o700)
source='BASELINE_JSON='+repr((old/'native-preparation-r2/before-row-fingerprints.json').read_text())+'\n'+(p/'balance-post-native-proof.py').read_text()
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=source,text=True,capture_output=True)
if r.returncode:(out/'error.private.log').write_text(r.stderr);raise RuntimeError('只读核对未完成，请保留现场检查')
subprocess.run(['docker','cp','mk-select-demo-api:/tmp/balance-post-native-proof/.',str(out)],check=True,capture_output=True);print(json.dumps(json.loads(r.stdout)))
