"""仅服务器：把本次实操库备份恢复到临时库，核对0055到0056升级。"""
from pathlib import Path
import importlib.util
import hashlib,json,os,platform,secrets,subprocess,time,traceback,uuid

assert platform.system() == 'Linux', '仅在服务器执行'
os.umask(0o077)
base=Path('/opt/hrms-release-backups')
backup=base/'parallel-demo-restore-20261201-r1'
output=base/'parallel-demo-upgrade-copy-20261201-r2'
output.mkdir(mode=0o700)
spec=importlib.util.spec_from_file_location('restore_helper',base/'parallel-upgrade-preparation-20261201-r1/restore-with-annual-history.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
state=json.loads((backup/'verification.json').read_text())
assert state['status']=='PASS'
assert hashlib.sha256((backup/'business.dump').read_bytes()).hexdigest()==state['backup_sha256']
image=json.loads((base/'parallel-access-5eabae5-20261201-r2/api-audit.json').read_text())['image']
assert image=='sha256:933a1e9eb9ba4335585f4890ebcf5cfad30d7cf4da8008cf942a5c5eb0a7724b'
report=dict(status='NEEDS-FIX',scope='CURRENT_DEMO_BACKUP_COPY_UPGRADE_ONLY',api_image=image,
    backup_sha256=state['backup_sha256'],backup_snapshot_time_utc=state['source_snapshot_time_utc'],
    formal_unchanged=True,demo_unchanged=True,ports_published=False,not_safari_or_full_system_acceptance=True)
key='parallel-copy-'+uuid.uuid4().hex[:12];net=key+'-net';pg=key+'-pg'
network_created=postgres_created=False
log=(output/'operations.private.log').open('x')
env=output/'temporary.env'
def run(command,**kwargs):
    return subprocess.run(command,check=True,stdout=log,stderr=log,timeout=180,**kwargs)
def helper(code, runtime_image=image):
    result=subprocess.run(['docker','run','--rm','-i','--pull=never','--network',net,
        '--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','--cpus','.25','--memory','512m',
        '--pids-limit','128','--cap-drop','ALL','--security-opt','no-new-privileges',
        '-e','PYTHONDONTWRITEBYTECODE=1','--env-file',str(env),'--entrypoint','python',runtime_image,'-'],
        input=code,text=True,capture_output=True,timeout=180)
    if result.returncode:
        (output/('helper-error-'+str(time.time_ns())+'.private.log')).write_text(result.stderr)
        raise RuntimeError('临时副本核对未完成')
    return json.loads(result.stdout)
try:
    assert module.image_id('mk-select-demo-api')==state['source_api_image']
    secret=json.loads(subprocess.check_output(['docker','exec','mk-select-demo-api','python','-c',
        'import json;from app.core.config import get_settings;print(json.dumps({"key":get_settings().SECRET_KEY}))']))['key']
    password=secrets.token_urlsafe(32)
    env.write_text('\n'.join(['POSTGRES_USER=restorecheck','POSTGRES_DB=restorecheck','POSTGRES_PASSWORD='+password,
        'APP_ENV=production','DATABASE_URL=postgresql+asyncpg://restorecheck:'+password+'@restore-db:5432/restorecheck',
        'REDIS_URL=redis://unused:6379/0','SECRET_KEY='+secret,'CSRF_SECRET='+secrets.token_urlsafe(40),
        'TZ=Asia/Shanghai','PGTZ=Asia/Shanghai'])+'\n')
    run(['docker','network','create','--internal',net]);network_created=True
    run(['docker','create','--pull=never','--name',pg,'--network',net,'--network-alias','restore-db',
        '--cpus','.25','--memory','512m','--pids-limit','128','--tmpfs','/var/lib/postgresql/data:rw,nosuid,size=384m',
        '--env-file',str(env),state['postgres_image']]);postgres_created=True
    run(['docker','start',pg])
    for _ in range(40):
        if subprocess.run(['docker','exec',pg,'sh','-ec',
            'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U restorecheck -d restorecheck -Atqc "SELECT 1"'],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10).returncode==0:break
        time.sleep(1)
    else:raise RuntimeError('临时副本尚未就绪')
    with (backup/'business.dump').open('rb') as archive:
        run(['docker','exec','-i',pg,'pg_restore','--exit-on-error','--no-owner','--no-acl','-U','restorecheck','-d','restorecheck'],stdin=archive)
    snapshot=module.SNAPSHOT_CODE.replace("engine=get_engine()", "engine=get_engine()\n assert str(engine.url).endswith('/restorecheck')")
    before=helper(snapshot)
    original=json.loads((backup/'source-fingerprints.json').read_text())
    assert before['tables']==original['tables']
    (output/'before-fingerprints.private.json').write_text(json.dumps(before,indent=2)+'\n')
    revision_code="""import asyncio,json
from sqlalchemy import text
from app.core.db import get_engine
async def main():
 e=get_engine()
 async with e.connect() as d:
  await d.execute(text('SET TRANSACTION READ ONLY'))
  print(json.dumps(dict(revision=await d.scalar(text('SELECT version_num FROM alembic_version')))))
 await e.dispose()
asyncio.run(main())"""
    assert helper(revision_code)['revision']=='0055_annual_balance_events'
    history_before=helper(module.ANNUAL_CHECK_CODE, state['source_api_image'])
    run(['docker','run','--rm','--pull=never','--network',net,'--read-only','--tmpfs','/tmp:rw,nosuid,size=64m',
        '--cpus','.25','--memory','512m','--pids-limit','128','--env-file',str(env),image,'alembic','upgrade','head'])
    after=helper(snapshot)
    (output/'after-fingerprints.private.json').write_text(json.dumps(after,indent=2)+'\n')
    assert helper(revision_code)['revision']=='0056_annual_recovery'
    new={'payroll_annual_recovery','payroll_annual_recovery_event'}
    assert set(after['tables'])==set(before['tables'])|new
    for name,value in before['tables'].items():
        assert value['columns']==after['tables'][name]['columns'],name
        if name!='alembic_version':assert value==after['tables'][name],name
        else:assert value['count']==after['tables'][name]['count']==1
    assert all(after['tables'][name]['count']==0 for name in new)
    for section in ('constraints','indexes'):
        remaining=[r for r in after[section] if r[0] not in new]
        assert before[section]==remaining,section
    assert before['database_properties']==after['database_properties']
    history_after=helper(module.ANNUAL_CHECK_CODE)
    assert history_before==history_after and history_after['status']=='PASS'
    report.update(status='PASS',source_revision='0055_annual_balance_events',target_revision='0056_annual_recovery',
        original_tables_checked=len(before['tables']),original_rows_checked=sum(r['count'] for r in before['tables'].values()),
        original_fields_rows_constraints_indexes_preserved_except_migration_marker=True,
        role_and_account_fields_preserved=True,new_recovery_tables_empty=True,old_annual_history_and_signatures_verified=True,
        database_properties_preserved=True,private_key_not_exported=True,
        only_new_tables=sorted(new),full_host_acl_and_company_recovery_target_not_accepted=True)
except Exception as exc:
    report['error_type']=type(exc).__name__
    (output/'error.private.log').write_text(traceback.format_exc())
finally:
    clean=True
    for command,needed in [(['docker','rm','-f',pg],postgres_created),(['docker','network','rm',net],network_created)]:
        if needed:
            try:clean &= subprocess.run(command,stdout=log,stderr=log,timeout=30).returncode==0
            except Exception:clean=False
    env.unlink(missing_ok=True);log.close();report['temporary_resources_cleaned']=clean
    if not clean:report['status']='NEEDS-FIX'
    (output/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS' else 1)
