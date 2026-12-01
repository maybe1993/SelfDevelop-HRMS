"""仅切换0073的静态网页。原后台、数据库、缓存和两个入口继续运行。"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import time
from urllib.parse import quote

root=Path('/opt/hrms-release-backups')
site=root/'demo-proof-0073-safari-20261202-r1'
candidate=root/'parallel-payroll-web-b09bbf1-20261201-confirm-leave-proof-r6'
run_dir=root/'demo-proof-0073-web-0ae61f04-r1'
shared='mk-select-demo-net'
os.umask(0o077)
def read(p):
    return json.loads(p.read_text())
def save(p, obj):
    part=p.with_name(p.name+'.next')
    with part.open('w') as out:json.dump(obj,out,indent=2)
    os.chmod(part,0o600)
    os.replace(part,p)
def call(args, timeout=35):
    return sp.check_output(args,stderr=log,timeout=timeout)
def docker(*args):
    return call(['docker',*args]).decode().strip()
def inspect(ref,kind='container'):
    return json.loads(docker(kind,'inspect',ref))[0]
def sha(b):
    return hashlib.sha256(b).hexdigest()
def ready(files):
    expected=sorted(files)
    assert len(expected)==5 and 'index.html' in expected
    for attempt in range(25):
        try:
            for name in expected:
                assert sha(call(['curl','-fsS','--max-time','3','http://127.0.0.1:18091/'+quote(name)]))==files[name]
            assert json.loads(call(['curl','-fsS','--max-time','3','http://127.0.0.1:18091/readyz']))['checks']=={'database':'ok','redis':'ok'}
            return
        except (sp.SubprocessError,AssertionError,ValueError):
            time.sleep(1)
    raise RuntimeError('实操站页面或后台未就绪')
def reload(proxies):
    for ref in proxies:docker('exec',ref,'nginx','-t')
    for ref in proxies:docker('exec',ref,'nginx','-s','reload')
def core(s):
    snap={}
    for k in ('api','postgres','redis'):
        info=inspect(s['candidate_ids'][k])
        assert info['Config']['Labels']['io.hrms.demo-switch']==s['key'] and info['State']['Running']
        snap[k]=(info['Id'],info['Image'],info['State']['StartedAt'])
    return snap
def frozen_data(s):
    q="""SELECT json_build_object('proofs',COALESCE((SELECT json_agg(md5(concat_ws('|',id::text,sha256,employee_id::text,uploaded_by::text,created_at::text))) FROM leave_proof),'[]'),
    'requests',COALESCE((SELECT json_agg(md5(concat_ws('|',id::text,template_version_id::text,applicant_id::text,created_at::text))) FROM flow_instance),'[]'),
    'db', (SELECT version_num FROM alembic_version))"""
    return json.loads(docker('exec','-e','PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=10000',
        s['candidate_ids']['postgres'],'sh','-ec','exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -qAtc "$1"','sh',q))
def verified_data(before,after):
    assert before['db']==after['db']=='0073_leave_proof_original'
    for k in ('proofs','requests'):
        assert set(before[k]).issubset(after[k])
def update_state(s,old,webid,image,builder,assets,count,phase):
    assert s['phase']=='ACTIVE' and s['key']==old['site_key']
    s['candidate_ids']['web']=webid
    s.update(web_image=image,web_builder=builder,artifact_files=assets,web_tests=count)
    s['web_only_update']={'phase':phase,'archive':run_dir.name,'database_reused':True}
    save(site/'state.private.json',s)
def restore(old,s):
    prior=inspect(old['web_id'])
    assert prior['Image']==old['web_image'] and prior['Config']['Labels']['io.hrms.demo-switch']==s['key']
    new=inspect(old['new_id'])
    assert new['Config']['Labels']['io.hrms.web-only']==run_dir.name
    if new['State']['Running']:docker('stop',new['Id'])
    if new['Name'].lstrip('/')==s['web']:docker('rename',new['Id'],old['new_name'])
    if prior['Name'].lstrip('/')!=s['web']:docker('rename',prior['Id'],s['web'])
    if not prior['State']['Running']:docker('start',prior['Id'])
    reload(old['proxies'])
    ready(old['assets'])
    update_state(s,old,prior['Id'],old['web_image'],old['web_builder'],old['assets'],old['tests'],'ROLLED_BACK')
    old['phase']='ROLLED_BACK'; save(run_dir/'overlay.private.json',old)
def main(action):
    s=read(site/'state.private.json')
    assert s['phase']=='ACTIVE' and s['target_revision']=='0073_leave_proof_original'
    context=core(s)
    data=frozen_data(s)
    formal_names=docker('ps','--no-trunc','--filter','publish=8080','--format','{{.ID}}').split()
    assert len(formal_names)==1
    formal=inspect(formal_names[0])['State']['StartedAt']
    proxies=[v['id'] for v in s['proxy_candidates'].values()]
    assert len(proxies)==2
    for pid in proxies:
        v=inspect(pid)
        assert v['Config']['Labels']['io.hrms.demo-switch']==s['key'] and v['State']['Running']
        assert set(v['HostConfig']['PortBindings'])=={'80/tcp'} and v['HostConfig']['PortBindings']['80/tcp'][0]['HostPort']=='18091'
    if action=='rollback':
        restore(read(run_dir/'overlay.private.json'),s); return
    assert not (run_dir/'overlay.private.json').exists()
    proof=read(candidate/'web-tests.json')
    assert (candidate/'web-specific.exit').read_text().strip()=='0'
    assert proof['status']=='PASS' and proof['source_fingerprints_checked_before_and_after'] and proof['five_artifacts_equal']
    assert proof['total_tests']>0 and proof['total_tests']==sum(proof['completed_files'].values())
    manifest=read(candidate/'source-manifest.json')
    expected=read(run_dir/'expected-web.json')
    assert expected['reference']=='0ae61f042e2f0357a302e312a6031d97018c20d4'
    relevant={n:h for n,h in manifest['files'].items() if n.startswith('apps/web/') or n in ('infra/docker/web.Dockerfile','infra/docker/web-tested.Dockerfile')}
    assert relevant==expected['files']
    image=inspect(proof['runtime_image'],'image')
    assert image['Id']==proof['runtime_image'] and image['Config']['Labels']['org.opencontainers.image.revision']==manifest['revision']
    assert image['Config']['Labels']['io.hrms.source-manifest-sha256']==sha((candidate/'source-manifest.json').read_bytes())
    w=inspect(s['candidate_ids']['web']); assert w['State']['Running'] and w['Image']==s['web_image']
    assert w['Config']['Labels']['io.hrms.demo-switch']==s['key'] and w['Name']=='/'+s['web']
    assert not w['Mounts'] and not w['HostConfig'].get('PortBindings')
    assert set(w['NetworkSettings']['Networks'])=={shared,s['network']}
    assert (image['Config'].get('User') or '')==(w['Config'].get('User') or '')
    for k in ('Entrypoint','Cmd','Healthcheck','Env'):
        assert image['Config'].get(k)==w['Config'].get(k),k
    old={'phase':'PREPARING','site_key':s['key'],'web_id':w['Id'],'web_image':w['Image'],'web_builder':s['web_builder'],
         'assets':s['artifact_files'],'tests':s['web_tests'],'new_name':s['web']+'-proof-confirm-next','proxies':proxies}
    ready(old['assets'])
    args=['create','--pull=never','--name',old['new_name'],'--label','io.hrms.demo-switch='+s['key'],
          '--label','io.hrms.web-only='+run_dir.name,'--network',s['network']]
    h=w['HostConfig']
    if h.get('NanoCpus'):args+=['--cpus',str(h['NanoCpus']/1e9)]
    if h.get('Memory'):args+=['--memory',str(h['Memory'])]
    if h.get('PidsLimit'):args+=['--pids-limit',str(h['PidsLimit'])]
    if h.get('ReadonlyRootfs'):args+=['--read-only']
    for path,opts in (h.get('Tmpfs') or {}).items():args+=['--tmpfs',path+':'+opts]
    for cap in h.get('CapDrop') or []:args+=['--cap-drop',cap]
    for opt in h.get('SecurityOpt') or []:args+=['--security-opt',opt]
    old['new_id']=docker(*args,image['Id'])
    save(run_dir/'overlay.private.json',old)
    try:
        docker('start',old['new_id'])
        for name,h in proof['assets'].items():
            assert docker('exec',old['new_id'],'sha256sum','/usr/share/nginx/html/'+name).split()[0]==h
        old['phase']='SWITCHING';save(run_dir/'overlay.private.json',old)
        docker('stop',w['Id'])
        docker('rename',w['Id'],s['web']+'-before-proof-confirm')
        docker('rename',old['new_id'],s['web'])
        docker('network','connect','--alias',s['web'],shared,old['new_id'])
        reload(proxies)
        ready(proof['assets'])
        address=inspect(old['new_id'])['NetworkSettings']['Networks'][shared]['IPAddress']
        for pid in proxies:
            assert {r.split()[0] for r in docker('exec',pid,'getent','hosts',s['web']).splitlines()}=={address}
        assert core(s)==context
        verified_data(data,frozen_data(s))
        assert inspect(formal_names[0])['State']['StartedAt']==formal
        update_state(s,old,old['new_id'],image['Id'],proof['builder_image'],proof['assets'],proof['total_tests'],'ACTIVE')
        old['phase']='ACTIVE';save(run_dir/'overlay.private.json',old)
    except BaseException:
        restore(old,s)
        raise
    out=dict(status='ACTIVE',requested_web_revision=expected['reference'],tested_revision=manifest['revision'],
             checked_web_sources=len(relevant),specific_tests=proof['total_tests'],tested_web_image=image['Id'],
             entry_assets_matched=len(proof['assets']),old_web_retained=True,both_proxies_resolve_new_web=True,
             same_api_database_cache_containers_and_start_times=True,existing_request_count=len(data['requests']),
             existing_proof_count=len(data['proofs']),existing_request_and_proof_identities_retained=True,
             no_database_migration_or_backup=True,formal_entry_unchanged=True)
    save(run_dir/'verification.json',out)
    print(json.dumps(out))
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=['activate','rollback'])
    args=a.parse_args()
    with (run_dir/'operations.private.log').open('ab') as log,Path('/opt/hrms-test-work/mk-select-demo/candidate-switch.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        main(args.action)
