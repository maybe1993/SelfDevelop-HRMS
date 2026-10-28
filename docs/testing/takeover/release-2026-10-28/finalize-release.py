import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT=Path('/opt/hrms'); STATE=Path('/opt/hrms-release-backups/fdb6039-20261028-r1'); TAG='fdb6039-20261028-r1'
os.chdir(ROOT); os.umask(0o077)
def run(args,data=None,check=True):
    r=subprocess.run(args,input=data,text=True,capture_output=True,env={**os.environ,'IMAGE_TAG':TAG,'HRMS_ROOT':str(ROOT),'RELEASE_DIR':str(STATE)})
    if check and r.returncode:raise RuntimeError('发布收尾检查未通过：'+args[0])
    return r

def container(name):return json.loads(run(['docker','inspect',name]).stdout)[0]
api=json.loads((STATE/'api-audit.json').read_text())['image']; web=json.loads((STATE/'web-audit.json').read_text())['image']
assert container('hrms-api-1')['Image']==api and container('hrms-web-1')['Image']==web
rotation=json.loads((STATE/'rotation-status.json').read_text());assert rotation['status']=='PASS' and rotation['session_revocation']['old_login_keys_remaining']==0
code='''import redis,json
from app.core.config import get_settings
r=redis.Redis.from_url(get_settings().REDIS_URL)
assert r.save()
print(json.dumps(dict(revocation_persisted=True,persistence_last_save=r.lastsave().isoformat())))
'''
persistence=json.loads(run(['docker','exec','-i','hrms-api-1','python','-'],code).stdout)
rotation['session_revocation'].update(persistence);(STATE/'rotation-status.json').write_text(json.dumps(rotation,indent=2)+'\n')
# 旧密钥已停用；将以后使用的回退入口更新为当前健康、干净的发布，避免重新启用旧口令。
assert not (STATE/'env.before-retired').exists()
shutil.copy2(STATE/'env.before',STATE/'env.before-retired')
shutil.copy2(ROOT/'.env',STATE/'env.before');(STATE/'env.before').chmod(0o600)
shutil.copy2(STATE/'rollback.json',STATE/'rollback-retired.json')
(STATE/'rollback.json').write_text(json.dumps({'services':{'api':{'image':api},'web':{'image':web}}},indent=2)+'\n')
old='sha256:bd3e4cd8b228aab2ff93aa4a9c5a1b64b772327d5ecf44a905c33661e8c956b9'
metadata=json.loads(run(['docker','image','inspect',old]).stdout)[0]
assert old!=api
names=[v.split('=',1)[0] for v in metadata['Config']['Env'] if v.split('=',1)[0] in ('POSTGRES_PASSWORD','REDIS_PASSWORD','SECRET_KEY','CSRF_SECRET')]
assert names
ids=run(['docker','ps','-aq']).stdout.split()
if ids:
    assert all(x['Image']!=old for x in json.loads(run(['docker','inspect',*ids]).stdout))
retired=dict(image=old,repo_tags=metadata.get('RepoTags'),repo_digests=metadata.get('RepoDigests'),application_secret_names=names,external_copies='NOT VERIFIED')
run(['docker','image','rm',old])
assert run(['docker','image','inspect',old],check=False).returncode!=0
retired['removed_from_current_daemon']=True
# 只处理本轮明确观察到的旧测试构建容器，不做全局 prune。
legacy=run(['docker','inspect','fb6241adaa6d'],check=False)
if legacy.returncode==0:
    c=json.loads(legacy.stdout)[0]
    assert c['Config']['Cmd']==['/bin/sh','-c','npm install --no-audit --no-fund']
    run(['docker','rm','-f',c['Id']])
run(['docker','image','rm','hrms-web-test:'+TAG],check=False)
(STATE/'retired-image.json').write_text(json.dumps(retired,indent=2)+'\n')
# 同版本再次发布：服务不应被换成另一份镜像或无故重新创建。
before={n:container(n)['Id'] for n in ['hrms-api-1','hrms-web-1','new-api-for-dev']}
repeat=run(['bash','infra/scripts/deploy.sh','activate'])
(STATE/'repeat-activation.log').write_text(repeat.stdout+repeat.stderr)
after={n:container(n)['Id'] for n in before};assert before==after
baseline=json.loads((STATE/'baseline.json').read_text())
assert after['new-api-for-dev']==baseline['new_api']
services={}
for name in ['hrms-api-1','hrms-web-1','hrms-postgres-1','hrms-redis-1','hrms-nginx-1']:
    c=container(name);assert c['State']['Health']['Status']=='healthy'
    services[name]={'id':c['Id'],'image':c['Image'],'health':c['State']['Health']['Status']}
http={}
for path in ['/','/healthz','/readyz']:
    code=run(['curl','--silent','--max-time','10','-o','/dev/null','-w','%{http_code}','http://127.0.0.1:8080'+path]).stdout
    assert code=='200';http[path]=int(code)
source_changes=[line for line in run(['docker','diff','hrms-api-1']).stdout.splitlines() if ' /app/app/' in line or ' /app/alembic/' in line]
assert not source_changes
migration=run(['docker','exec','hrms-api-1','alembic','current']).stdout.strip()
assert migration=='0016_w18_att_settings (head)'
assert run(['systemctl','is-active','nginx']).stdout.strip()=='active'
temporary=run(['docker','ps','-a','--format','{{.Names}}']).stdout.splitlines()
assert not any(n.startswith(('hrms-check-','hrms-takeover-')) for n in temporary)
report=dict(status='PASS',scope='本次部署与运行密钥整改；非完整业务验收',release=TAG,source_manifest_sha256=hashlib.sha256((STATE/'source-manifest.json').read_bytes()).hexdigest(),services=services,http=http,migration=migration,runtime_source_changes=source_changes,repeat_activation_preserved_container_ids=True,new_api_container_unchanged=True,host_nginx_active=True,temporary_test_containers_remaining=0,retired_image=retired,rotation=rotation,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
(STATE/'final-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(report,ensure_ascii=False,indent=2))
