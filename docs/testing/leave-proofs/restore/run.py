"""在本次服务器镜像建立合成库及还原副本，只输出去敏核对结果。"""
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys

os.umask(0o077)
p=Path(__file__).resolve().parent
base=p.parent/sys.argv[1]
assert p.parent == Path('/opt/hrms-release-backups')
report=json.loads((base/'proof-verification.json').read_text())
assert report['status']=='PASS'
image=report['image']
body=(p/'witness.py').read_text()
source=base/'review-source'
script=(source/'infra/scripts/run-tests.sh').read_text().split('mode=development\n',1)[0]
# 两次都从新登录开始。随机口令只在本次隔离容器中传递。
prefix='run_api env PROOF_SAMPLE_PASSWORD="$PROOF_SAMPLE_PASSWORD" '
script+='mode=development\nrun_api alembic upgrade head\n'+prefix+'python -c '+shlex.quote(body)+' seed\n'
script+='''docker exec "$pg" sh -ec 'pg_dump -Fc -U isolated isolated -f /tmp/proofs.dump && createdb -U isolated isolated_proofs_restored && pg_restore --exit-on-error -U isolated -d isolated_proofs_restored /tmp/proofs.dump'
'''
script+=prefix+'DATABASE_URL=postgresql+asyncpg://isolated:isolated-test-only@isolated-db:5432/isolated_proofs_restored python -c '+shlex.quote(body)+' verify\n'
(p/'run.sh').write_text(script)
def output(args):
    return subprocess.check_output(args,text=True).strip()
job='hrms-check-leaveproofrestore-'+secrets.token_hex(6)
env=dict(os.environ,DEPLOY_DIR=str(source),API_IMAGE=image,TEST_RUN_KEY=job,API_TEST_CPUS='1',
    PROOF_SAMPLE_PASSWORD=secrets.token_urlsafe(32),TEST_REPORT=str(p/'unused-probe.json'),
    POSTGRES_IMAGE=output(['docker','image','inspect','postgres:16-alpine','--format','{{.Id}}']),
    REDIS_IMAGE=output(['docker','image','inspect','redis:7-alpine','--format','{{.Id}}']))
with (p/'run.log').open('x') as log:
    run=subprocess.run(['bash',str(p/'run.sh')],env=env,stdout=log,stderr=subprocess.STDOUT)
raw=(p/'run.log').read_bytes()
records=[json.loads(line.split(' ',1)[1]) for line in raw.decode(errors='replace').splitlines() if line.startswith('PROOF_RESTORE_WITNESS ')]
same=(len(records)==2 and [r['mode'] for r in records]==['seed','verify'] and records[0]['signature']==records[1]['signature'])
clean=not output(['docker','ps','-aq','--filter','label=io.hrms.check-run='+job]) and not output(['docker','network','ls','-q','--filter','label=io.hrms.check-run='+job])
evidence=dict(status='PASS' if not run.returncode and same and clean else 'NEEDS_REVIEW',scope='SYNTHETIC_LEAVE_PROOF_BACKUP_RESTORE',
    candidate=report['candidate'],image=image,test_exit=run.returncode,temporary_resources_removed=clean,
    preserved_attachments_and_audit=same,completed_stages=[r['mode'] for r in records],log_sha256=sha256(raw).hexdigest())
if evidence['status']=='PASS':
    evidence.update(formats=['PDF','JPEG','PNG'],preserved_originals=3,preserved_prior_downloads=3,new_authorized_downloads=2,
        superseded_file_denied_after_restore=True,unrelated_employee_denied_after_restore=True)
(p/'verification.json').write_text(json.dumps(evidence,indent=2)+'\n')
print(json.dumps(evidence))
sys.exit(0 if evidence['status']=='PASS' else 1)
