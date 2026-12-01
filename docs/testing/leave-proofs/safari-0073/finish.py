"""复核候选已就绪后仅切换独立站；复核实际入口后再添加合成样例。"""
import json,subprocess,sys,os
from pathlib import Path
root=Path('/opt/hrms-release-backups')
tools=root/'demo-proof-0073-tools-20261202-r1'
site=root/'demo-proof-0073-safari-20261202-r1'
os.umask(0o077)
assert (tools/'prepare.exit').read_text().strip()=='0'
report=json.loads((site/'verification.json').read_text())
assert report['status']=='READY_FOR_REVIEW' and report['proof_copy_checked']
assert report['api_tests_each_mode']==[105,105] and report['web_tests']>=26
with (tools/'activate.private.log').open('xb') as f:
    subprocess.run([sys.executable,str(tools/'demo-candidate-switch.py'),'activate','--execute','--state',str(site)],
                   stdout=f,stderr=f,check=True)
with (tools/'after-switch.private.log').open('xb') as f:
    subprocess.run([sys.executable,str(tools/'active-check.py')],stdout=f,stderr=f,check=True)
with (tools/'seed.private.log').open('xb') as f:
    subprocess.run([sys.executable,str(tools/'do-seed.py')],stdout=f,stderr=f,check=True)
