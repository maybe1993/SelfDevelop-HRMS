"""仅为独立 Safari 实操环境准备已验证的 0072 副本。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
root = Path('/opt/hrms-release-backups')
tools = root/'demo-comp-0072-tools-20261202-r1'
api = root/'demo-comp-966d0ffe-api-20261202-r1'
web = root/'demo-comp-966d0ffe-web-20261202-r1'
prior = root/'demo-contract-0065-safari-r1'
new = root/'demo-comp-0072-safari-20261202-r1'
os.umask(0o077)
def info(path):
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
def load(path):
    return json.loads(path.read_text())
assert all((p/'runner.exit').read_text().strip()=='0' for p in (api,web))
a = load(api/'api-targeted-verification.json')
w = load(web/'web-tests.json')
assert a['status']==w['status']=='PASS' and a['tests_each_mode']==[99,99]
assert len(w['completed_files'])==4 and w['total_tests']==sum(w['completed_files'].values())
assert (api/'source-manifest.json').read_bytes()==(web/'source-manifest.json').read_bytes()
assert info(tools/'verify-backup-restore.py')['sha256']=='df1967e84aa62a01d12b6fa22614fd83900d95502defcefd764de3a231ae91e3'
evidence=dict(api_manifest=info(api/'source-manifest.json'),web_manifest=info(web/'source-manifest.json'),
              api_image=a['image'],web_image=w['runtime_image'],web_builder=w['builder_image'],
              api_tests={**info(api/'api-targeted-verification.json'),'tests_each_mode':a['tests_each_mode']},
              web_tests={**info(web/'web-tests.json'),'total_tests':w['total_tests']},
              upgrade=info(root/'fresh-demo-0065-to-0072-20261202-r3/verification.json'),
              upgrade_manifest=info(root/'parallel-payroll-check-744b68a-20261201-leave-catalog-crossyear-r3/source-manifest.json'))
ev=tools/'verified-inputs.json'
with ev.open('x') as f:
    json.dump(evidence,f,indent=2)
old=load(prior/'state.private.json')
assert old['phase']=='ACTIVE' and old['target_revision']=='0065_contract_manual_change'
subprocess.run([sys.executable,str(tools/'demo-candidate-switch.py'),'prepare','--execute','--state',str(new),
                '--previous-state',str(prior),'--evidence',str(ev),'--evidence-sha256', info(ev)['sha256'],
                '--source-redis',old['redis']],check=True)
