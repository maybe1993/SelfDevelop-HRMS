"""服务器独立 0074 站已切换后，校验准确目标再准备 Safari 演示资料。"""
import fcntl
import json
import os
import secrets
import subprocess
from pathlib import Path

os.umask(0o077)
root = Path('/opt/hrms-release-backups')
site = root / 'demo-period-0074-safari-20261202-r1'
tools = root / 'demo-period-0074-safari-tools-20261202-r1'
assert Path(__file__).resolve().parent == tools and (tools/'seed.py').is_file()
lock = (tools/'sample.lock').open('a')
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def target():
    s = json.loads((site/'state.private.json').read_text())
    assert s['phase'] == 'ACTIVE' and s['target_revision'] == '0074_payroll_attendance_period'
    values = []
    for kind in ('api', 'postgres'):
        cid = s['candidate_ids'][kind]
        info = json.loads(subprocess.check_output(['docker','inspect',cid]))[0]
        assert info['Id'] == cid and info['State']['Running']
        assert info['Config']['Labels']['io.hrms.demo-switch'] == s['key']
        values.append(info)
    api, db = values
    assert api['Image'] == s['api_image']
    nets = set(db['NetworkSettings']['Networks']) & set(api['NetworkSettings']['Networks'])
    ips = [db['NetworkSettings']['Networks'][name]['IPAddress'] for name in nets]
    assert ips and all(ips)
    db_name = subprocess.check_output(['docker','exec',db['Id'],'printenv','POSTGRES_DB'],text=True).strip()
    assert db_name
    return api['Id'], ips, db_name


target()
credential = tools/'employee.private.json'
if not credential.exists():
    with credential.open('x') as f:
        json.dump(dict(username='per74_employee',password=secrets.token_urlsafe(30)+'a9!'),f)
assert not credential.is_symlink() and credential.stat().st_mode & 0o777 == 0o600
account = json.loads(credential.read_text())
for step in ('seed','attendance'):
    api, ips, db_name = target()
    report = tools/(step+'-verification.json')
    if report.exists():
        assert json.loads(report.read_text())['api_id'] == api
        continue
    request = dict(**account, step=step, database_ips=ips, database_name=db_name)
    with (tools/(step+'.private.log')).open('ab') as log:
        result = subprocess.run(['docker','exec','-i',api,'python','-c',(tools/'seed.py').read_text()],
            input=json.dumps(request).encode(), stdout=subprocess.PIPE, stderr=log, timeout=300)
    if result.returncode:
        raise SystemExit(step + ' 未完成，请核对该步骤的服务器记录')
    output = json.loads(result.stdout)
    assert output['status']=='PASS'
    with report.open('x') as f:
        json.dump(dict(output,api_id=api),f,ensure_ascii=False,indent=2)
    print(json.dumps(output,ensure_ascii=False))
