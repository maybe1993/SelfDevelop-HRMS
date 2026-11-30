from pathlib import Path
import subprocess,json,secrets,time,uuid,hashlib,traceback,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-recovery-api-78c7969-20261130-r1');backup=p.parent/'field-auto-form-487cece-20261130-r8/formal-restore-r1';out=p/'formal-migration-preflight-r1';out.mkdir(mode=0o700)
report=dict(status='NEEDS-FIX',scope='FORMAL_BACKUP_COPY_MIGRATION_ONLY',formal_not_changed=True,temporary_ports_published=False)
state=json.loads((backup/'verification.json').read_text());assert state['status']=='PASS'
api=json.loads((p/'api-audit.json').read_text())['image'];pgimage=state['postgres_image']
assert hashlib.sha256((backup/'business.dump').read_bytes()).hexdigest()==state['backup_sha256']
key='field-preflight-'+uuid.uuid4().hex[:10];net=key+'-net';pg=key+'-pg';network_created=False;pg_created=False
password=secrets.token_urlsafe(32);env=out/'temporary.env'
env.write_text('\n'.join(['POSTGRES_USER=restorecheck','POSTGRES_DB=restorecheck','POSTGRES_PASSWORD='+password,'APP_ENV=production','DATABASE_URL=postgresql+asyncpg://restorecheck:'+password+'@restore-db:5432/restorecheck','REDIS_URL=redis://unused:6379/0','SECRET_KEY='+secrets.token_urlsafe(40),'CSRF_SECRET='+secrets.token_urlsafe(40),'TZ=Asia/Shanghai','PGTZ=Asia/Shanghai'])+'\n')
log=(out/'operations.private.log').open('x')
def run(cmd,**kw):return subprocess.run(cmd,check=True,stdout=log,stderr=log,**kw)
def helper(code):
 r=subprocess.run(['docker','run','-i','--rm','--pull=never','--network',net,'--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','--cpus','.25','--memory','512m','-e','PYTHONDONTWRITEBYTECODE=1','--env-file',str(env),'--entrypoint','python',api,'-'],input=code,text=True,capture_output=True)
 if r.returncode:
  (out/('helper-error-'+str(time.time_ns())+'.private.log')).write_text(r.stderr);raise RuntimeError('临时库核对未完成')
 return json.loads(r.stdout)
snapshot='''import asyncio,json,hashlib
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
async def main():
 assert get_settings().DATABASE_URL.endswith('/restorecheck')
 engine=get_engine()
 async with engine.connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  result={}
  names=(await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars().all()
  for name in names:
   assert name.replace('_','').isalnum()
   rows=(await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars().all()
   drop={'role':{'field_visibility'},'app_user':{'session_version'},'alembic_version':{'version_num'},'payroll_detail':{'annual_payroll_basis'}}.get(name,set())
   rows=[{k:v for k,v in row.items() if k not in drop} for row in rows]
   payload=json.dumps(sorted(rows,key=lambda row:json.dumps(row,sort_keys=True,default=str)),sort_keys=True,default=str,separators=(',',':'))
   fields=(await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:n ORDER BY ordinal_position"),{'n':name})).scalars().all()
   result[name]={'count':len(rows),'sha256':hashlib.sha256(payload.encode()).hexdigest(),'fields':list(fields)}
  print(json.dumps(result))
 await engine.dispose()
asyncio.run(main())'''
expected_code='''import asyncio,json,ast
from pathlib import Path
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
async def main():
 assert get_settings().DATABASE_URL.endswith('/restorecheck')
 engine=get_engine()
 async with engine.connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  rows=(await db.execute(text("SELECT r.id,r.is_super,r.status,array_remove(array_agg(p.code),NULL) AS codes FROM role r LEFT JOIN role_permission rp ON rp.role_id=r.id LEFT JOIN permission p ON p.id=rp.permission_id GROUP BY r.id,r.is_super,r.status"))).mappings().all()
  tree=ast.parse(Path('/app/alembic/versions/0051_role_field_visibility.py').read_text());node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_legacy');ns={};exec(compile(ast.Module(body=[node],type_ignores=[]),'<migration-rule>','exec'),ns)
  policies={str(row['id']):ns['_legacy'](set(row['codes']),row['is_super']) for row in rows};active=[row['id'] for row in rows if row['status']=='active' and policies[str(row['id'])]]
  changed=list((await db.execute(text('SELECT DISTINCT user_id FROM user_role WHERE role_id=ANY(:ids)'),{'ids':active})).scalars())
  versions={str(uid):v for uid,v in (await db.execute(text('SELECT id,session_version FROM app_user'))).all()}
  print(json.dumps(dict(policies=policies,changed=changed,versions=versions,revision=await db.scalar(text('SELECT version_num FROM alembic_version')))))
 await engine.dispose()
asyncio.run(main())'''
actual_code=expected_code.replace("  tree=ast.parse", "  tree=ast.parse")
actual_code=actual_code.replace("policies={str(row['id']):ns['_legacy'](set(row['codes']),row['is_super']) for row in rows}","policies={str(i):v for i,v in (await db.execute(text('SELECT id,field_visibility FROM role'))).all()}")
try:
 run(['docker','network','create','--internal',net]);network_created=True
 run(['docker','create','--pull=never','--name',pg,'--network',net,'--network-alias','restore-db','--cpus','.5','--memory','512m','--pids-limit','128','--tmpfs','/var/lib/postgresql/data:rw,nosuid,size=384m','--env-file',str(env),pgimage]);pg_created=True;run(['docker','start',pg])
 for _ in range(30):
  if subprocess.run(['docker','exec',pg,'sh','-ec','PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U restorecheck -d restorecheck -Atqc "SELECT 1"'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
  time.sleep(1)
 else:raise RuntimeError('临时数据库尚未就绪')
 with (backup/'business.dump').open('rb') as f:run(['docker','exec','-i',pg,'pg_restore','--exit-on-error','--no-owner','--no-acl','-U','restorecheck','-d','restorecheck'],stdin=f)
 before=helper(snapshot);expected=helper(expected_code);assert expected['revision']=='0050_piecework_sources'
 run(['docker','run','--rm','--pull=never','--network',net,'--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','--cpus','.5','--memory','512m','-e','PYTHONDONTWRITEBYTECODE=1','--env-file',str(env),api,'alembic','upgrade','head'])
 after=helper(snapshot);actual=helper(actual_code)
 old_basis=helper('''import asyncio,json
from sqlalchemy import text
from app.core.db import get_engine
async def main():
 e=get_engine()
 async with e.connect() as d:
  await d.execute(text('SET TRANSACTION READ ONLY'))
  print(json.dumps(dict(nonnull=await d.scalar(text('SELECT count(*) FROM payroll_detail WHERE annual_payroll_basis IS NOT NULL')))))
 await e.dispose()
asyncio.run(main())''')
 assert old_basis['nonnull']==0
 assert actual['revision']=='0056_annual_recovery' and actual['policies']==expected['policies']
 assert set(actual['versions'])==set(expected['versions'])
 for uid,v in expected['versions'].items():assert actual['versions'][uid]==v+(int(uid) in expected['changed'])
 assert len(before)==106 and set(after)==set(before)|{'payroll_annual_plan','payroll_annual_record','payroll_annual_balance_event','payroll_annual_recovery','payroll_annual_recovery_event'}
 assert after['payroll_annual_plan']['count']==0 and after['payroll_annual_record']['count']==0 and after['payroll_annual_balance_event']['count']==0
 assert after['payroll_annual_recovery']['count']==0 and after['payroll_annual_recovery_event']['count']==0
 for n in before:
  assert before[n]['count']==after[n]['count'] and before[n]['sha256']==after[n]['sha256'],n
  assert after[n]['fields']==before[n]['fields']+(['field_visibility'] if n=='role' else ['annual_payroll_basis'] if n=='payroll_detail' else []),n
 report.update(status='PASS',tables_checked=106,original_fields_and_rows_preserved=True,old_role_display_policies_checked=len(expected['policies']),changed_login_versions=len(expected['changed']),unchanged_login_versions=len(expected['versions'])-len(expected['changed']),revision=actual['revision'],only_added_columns=['role.field_visibility','payroll_detail.annual_payroll_basis'],new_tables=5,annual_tables_empty=True,new_balance_events_empty=True,new_recovery_tables_empty=True,old_annual_basis_still_null=True,backup_reused_from_verified_restore=True,not_a_fresh_release_backup=True,api_image=api,backup_sha256=state['backup_sha256'],no_formal_migration=True)
except Exception as exc:
 (out/'error.private.log').write_text(traceback.format_exc());report['error_type']=type(exc).__name__
finally:
 cleaned=True
 for command,needed in [(['docker','rm','-f',pg],pg_created),(['docker','network','rm',net],network_created)]:
  if needed:cleaned &= subprocess.run(command,stdout=log,stderr=log).returncode==0
 env.unlink(missing_ok=True);log.close();report['temporary_resources_cleaned']=cleaned
 if not cleaned:report['status']='NEEDS-FIX'
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS' else 1)
