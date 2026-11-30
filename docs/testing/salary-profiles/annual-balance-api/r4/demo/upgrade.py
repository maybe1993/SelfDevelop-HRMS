"""仅升级现有隔离实操库，保留原行及账户；不操作正式发布。"""
from pathlib import Path
import subprocess,json,hashlib,os,time
os.umask(0o077)
base=Path('/opt/hrms-release-backups')
p=base/'annual-balance-api-4785fcd-20261130-r4'
w=base/'annual-balance-web-5b87bfd-20261130-r2'
out=p/'demo-upgrade-r1';out.mkdir(mode=0o700)
state=Path('/opt/hrms-test-work/mk-select-demo')
report=dict(status='NEEDS-FIX',scope='SYNTHETIC_BACKUP_UPGRADE_AND_DEPLOY_ONLY',formal_not_changed=True,not_native_acceptance=True)
read=lambda cmd:subprocess.check_output(cmd,text=True).strip()
log=(out/'operations.private.log').open('x')
def run(cmd,**kw):return subprocess.run(cmd,check=True,stdout=log,stderr=log,**kw)
def load(f):return json.loads(f.read_text())
assert load(p/'api-foundation-verification.json')['tests_each_mode']==[25,25]
assert load(w/'web-tests.json')['specific_tests']==52
assert load(w/'api-component-source-match.json')['api_component']==p.name
images={'api':load(p/'api-audit.json')['image'],'web':load(w/'web-audit.json')['image']}
for kind in images:assert read(['docker','image','inspect','hrms-'+kind+':'+(p.name if kind=='api' else w.name),'--format','{{.Id}}'])==images[kind]
names=set(read(['docker','ps','--format','{{.Names}}']).splitlines())
assert {'mk-select-demo-'+n for n in ['api','web','pg','redis','proxy','direct']}<=names
formal={n:read(['docker','inspect',n,'--format','{{.Id}} {{.Image}} {{.State.StartedAt}}']) for n in ['hrms-api-1','hrms-web-1','hrms-postgres-1','hrms-redis-1','hrms-nginx-1','new-api-for-dev']}
formal_revision=read(['docker','exec','hrms-postgres-1','sh','-ec','psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT version_num FROM alembic_version"'])
assert formal_revision=='0050_piecework_sources'
assert read(['docker','exec','mk-select-demo-pg','psql','-U','isolated','-d','mk_select_demo','-Atqc','SELECT version_num FROM alembic_version'])=='0051_role_field_visibility'
previous={k:read(['docker','inspect','mk-select-demo-'+k,'--format','{{.Image}}']) for k in ['api','web']}
(out/'previous-components.json').write_text(json.dumps(previous,indent=2)+'\n')
common=['docker','run','--rm','--pull=never','--network','mk-select-demo-net','--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','--cpus','.25','--memory','512m','--env-file',str(state/'demo.env')]
snapshot='''import asyncio,json,hashlib,os
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 baseline=json.loads(os.environ.get('BASELINE_FIELDS','{}'));result={};engine=get_engine()
 async with engine.connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars())
  for name in names:
   assert name.replace('_','').isalnum()
   fields=list((await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"),{'name':name})).scalars())
   rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
   rows=[{k:v for k,v in r.items() if k in baseline.get(name,fields)} for r in rows]
   body=json.dumps(sorted(rows,key=lambda r:json.dumps(r,sort_keys=True,default=str)),sort_keys=True,default=str,separators=(',',':'))
   result[name]=dict(fields=fields,count=len(rows),sha256=hashlib.sha256(body.encode()).hexdigest())
  print(json.dumps(result))
 await engine.dispose()
asyncio.run(main())'''
def snap(baseline=None):
 cmd=common+(['-e','BASELINE_FIELDS='+json.dumps({n:v['fields'] for n,v in baseline.items()})] if baseline else [])+['--entrypoint','python',images['api'],'-c',snapshot]
 r=subprocess.run(cmd,text=True,capture_output=True)
 if r.returncode:(out/'snapshot-error.private.log').write_text(r.stderr);raise RuntimeError('隔离资料核对未完成')
 return json.loads(r.stdout)
try:
 run(['docker','stop','mk-select-demo-api','mk-select-demo-web'])
 before=snap();assert len(before)==106
 (out/'before-fingerprints.json').write_text(json.dumps(before,indent=2)+'\n')
 with (out/'demo-before.dump').open('xb') as f:subprocess.run(['docker','exec','mk-select-demo-pg','pg_dump','-U','isolated','-d','mk_select_demo','-Fc'],check=True,stdout=f,stderr=log)
 run(common+[images['api'],'alembic','upgrade','head'])
 after=snap(before);assert set(after)==set(before)|{'payroll_annual_plan','payroll_annual_record','payroll_annual_balance_event'}
 for name in before:
  assert after[name]['fields']==before[name]['fields']+(['annual_payroll_basis'] if name=='payroll_detail' else []),name
  if name!='alembic_version':assert (after[name]['count'],after[name]['sha256'])==(before[name]['count'],before[name]['sha256']),name
 assert all(after[n]['count']==0 for n in set(after)-set(before))
 (out/'after-fingerprints.json').write_text(json.dumps(after,indent=2)+'\n')
 assert read(['docker','exec','mk-select-demo-pg','psql','-U','isolated','-d','mk_select_demo','-Atqc','SELECT version_num FROM alembic_version'])=='0055_annual_balance_events'
 assert read(['docker','exec','mk-select-demo-pg','psql','-U','isolated','-d','mk_select_demo','-Atqc','SELECT count(*) FROM payroll_detail WHERE annual_payroll_basis IS NOT NULL'])=='0'
 run(['docker','rm','mk-select-demo-api','mk-select-demo-web'])
 for kind,cpu,memory in [('api','.5','512m'),('web','.125','128m')]:
  run(['docker','run','-d','--pull=never','--name','mk-select-demo-'+kind,'--network','mk-select-demo-net','--network-alias',kind,
       *(['--env-file',str(state/'demo.env')] if kind=='api' else []),'--cpus',cpu,'--memory',memory,images[kind]])
 run(['docker','restart','mk-select-demo-proxy','mk-select-demo-direct'])
 for _ in range(45):
  r=subprocess.run(['curl','-fsS','--max-time','3','http://127.0.0.1:18091/readyz'],capture_output=True)
  if r.returncode==0 and json.loads(r.stdout).get('checks')=={'database':'ok','redis':'ok'}:break
  time.sleep(1)
 else:raise RuntimeError('隔离新版本未就绪，请保留现场检查')
 assert read(['curl','-sS','-o','/dev/null','-w','%{http_code}','http://127.0.0.1:18091/'])=='200'
 # 升级核对已比较原字段；服务启动不能更改任何行。
 running=snap(before)
 assert running==after
 assert formal=={n:read(['docker','inspect',n,'--format','{{.Id}} {{.Image}} {{.State.StartedAt}}']) for n in formal}
 report.update(status='PASS',api_image=images['api'],web_image=images['web'],api_component=p.name,web_component=w.name,
    revision='0055_annual_balance_events',original_tables=106,original_fields_and_rows_preserved=True,new_tables=3,new_tables_empty=True,
    old_annual_basis_null=True,backup_sha256=hashlib.sha256((out/'demo-before.dump').read_bytes()).hexdigest(),
    startup_did_not_change_rows=True,formal_revision=formal_revision,formal_and_other_app_components_unchanged=True,
    readyz_pass=True,entry_status=200,full_suites_not_interrupted=True)
except Exception as exc:
 import traceback
 (out/'error.private.log').write_text(traceback.format_exc());report['error_type']=type(exc).__name__
finally:
 log.close();(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS' else 1)
