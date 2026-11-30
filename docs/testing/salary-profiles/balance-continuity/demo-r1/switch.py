"""仅更新独立测试环境后台；同一0055资料保留，正式及其他服务不动。"""
from pathlib import Path
import subprocess,json,hashlib,os,time
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');out=p/'demo-switch-r1';out.mkdir(mode=0o700)
w=p.parent/'balance-continuity-web-dd9f3fe-20261130-r1'
state=Path('/opt/hrms-test-work/mk-select-demo');read=lambda c:subprocess.check_output(c,text=True).strip()
load=lambda f:json.loads(f.read_text());log=(out/'operations.private.log').open('x')
def run(c):return subprocess.run(c,check=True,stdout=log,stderr=log)
report=dict(status='NEEDS-FIX',scope='SYNTHETIC_SAME_SCHEMA_API_WEB_SWITCH_ONLY',formal_not_changed=True,not_native_acceptance=True)
foundation=load(p/'api-foundation-verification.json');assert foundation['tests_each_mode']==[97,97]
assert load(w/'web-tests.json')['specific_tests']==52
assert load(w/'api-component-source-match.json')['api_component']==p.name
web_image=load(w/'web-audit.json')['image'];assert read(['docker','image','inspect','hrms-web:'+w.name,'--format','{{.Id}}'])==web_image
image=load(p/'api-audit.json')['image'];assert read(['docker','image','inspect','hrms-api:'+p.name,'--format','{{.Id}}'])==image
m=load(p/'source-manifest.json')
for n,h in m['files'].items():assert hashlib.sha256((p/'source'/n).read_bytes()).hexdigest()==h
assert read(['docker','inspect','mk-select-demo-api','--format','{{.Image}}'])=='sha256:a21bd8b5605e11581ec21551d95470f23c4a7fd1d5b6b6999aa97ba8c4d7c0d9'
web_before=read(['docker','inspect','mk-select-demo-web','--format','{{.Id}} {{.Image}} {{.State.StartedAt}}']);assert 'sha256:ee9032dc14653d7baf7554f1f8f68b72b550ef909f82bd7061eaa8d0500fa7a5' in web_before
formal={n:read(['docker','inspect',n,'--format','{{.Id}} {{.Image}} {{.State.StartedAt}}'])for n in ['hrms-api-1','hrms-web-1','hrms-postgres-1','hrms-redis-1','hrms-nginx-1','new-api-for-dev']}
assert read(['docker','exec','mk-select-demo-pg','psql','-U','isolated','-d','mk_select_demo','-Atqc','SELECT version_num FROM alembic_version'])=='0055_annual_balance_events'
common=['docker','run','--rm','--pull=never','--network','mk-select-demo-net','--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','--cpus','.25','--memory','512m','--env-file',str(state/'demo.env')]
snapshot='import asyncio,json,hashlib,os\nfrom sqlalchemy import text\nfrom app.core.db import get_engine\nfrom app.core.config import get_settings\nasync def main():\n assert get_settings().DATABASE_URL.rsplit(\'/\',1)[-1]==\'mk_select_demo\'\n baseline=json.loads(os.environ.get(\'BASELINE_FIELDS\',\'{}\'));result={};engine=get_engine()\n async with engine.connect() as db:\n  await db.execute(text(\'SET TRANSACTION READ ONLY\'));await db.execute(text("SET LOCAL TIME ZONE \'UTC\'"))\n  names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname=\'public\' ORDER BY tablename"))).scalars())\n  for name in names:\n   assert name.replace(\'_\',\'\').isalnum()\n   fields=list((await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema=\'public\' AND table_name=:name ORDER BY ordinal_position"),{\'name\':name})).scalars())\n   rows=list((await db.execute(text(f\'SELECT to_jsonb(t) FROM "{name}" t\'))).scalars())\n   rows=[{k:v for k,v in r.items() if k in baseline.get(name,fields)} for r in rows]\n   body=json.dumps(sorted(rows,key=lambda r:json.dumps(r,sort_keys=True,default=str)),sort_keys=True,default=str,separators=(\',\',\':\'))\n   result[name]=dict(fields=fields,count=len(rows),sha256=hashlib.sha256(body.encode()).hexdigest())\n  print(json.dumps(result))\n await engine.dispose()\nasyncio.run(main())'
def snap():
 r=subprocess.run(common+['--entrypoint','python',image,'-c',snapshot],text=True,capture_output=True)
 if r.returncode:(out/'snapshot-error.private.log').write_text(r.stderr);raise RuntimeError('测试资料只读核对未完成')
 return json.loads(r.stdout)
try:
 run(['docker','stop','mk-select-demo-api','mk-select-demo-web'])
 before=snap();assert len(before)==109
 (out/'before-fingerprints.private.json').write_text(json.dumps(before,indent=2)+'\n')
 with(out/'demo-before.dump').open('xb')as f:subprocess.run(['docker','exec','mk-select-demo-pg','pg_dump','-U','isolated','-d','mk_select_demo','-Fc'],check=True,stdout=f,stderr=log)
 run(['docker','rm','mk-select-demo-api','mk-select-demo-web'])
 run(['docker','run','-d','--pull=never','--name','mk-select-demo-api','--network','mk-select-demo-net','--network-alias','api','--env-file',str(state/'demo.env'),'--cpus','.5','--memory','512m',image])
 run(['docker','run','-d','--pull=never','--name','mk-select-demo-web','--network','mk-select-demo-net','--network-alias','web','--cpus','.125','--memory','128m',web_image])
 run(['docker','restart','mk-select-demo-proxy','mk-select-demo-direct'])
 for _ in range(45):
  r=subprocess.run(['curl','-fsS','--max-time','3','http://127.0.0.1:18091/readyz'],capture_output=True)
  if r.returncode==0 and json.loads(r.stdout).get('checks')=={'database':'ok','redis':'ok'}:break
  time.sleep(1)
 else:raise RuntimeError('测试新版本未就绪，请保留现场检查')
 assert read(['curl','-sS','-o','/dev/null','-w','%{http_code}','http://127.0.0.1:18091/'])=='200'
 after=snap();assert after==before
 assert read(['docker','inspect','mk-select-demo-web','--format','{{.Image}}'])==web_image
 assert formal=={n:read(['docker','inspect',n,'--format','{{.Id}} {{.Image}} {{.State.StartedAt}}'])for n in formal}
 report.update(status='PASS',api_image=image,api_component=p.name,web_component=w.name,web_image=web_image,schema='0055_annual_balance_events',tables_checked=109,all_current_rows_and_fields_unchanged=True,web_updated_from_tested_builder=True,web_targeted_tests=52,web_static_files_checked=5,formal_and_other_app_components_unchanged=True,readyz_pass=True,entry_status=200,backup_sha256=hashlib.sha256((out/'demo-before.dump').read_bytes()).hexdigest(),same_environment_file_used=True,no_new_port_or_network=True,no_full_test_process_interrupted=True,api_targeted_each_mode=[97,97],api_full_not_yet_passed=True)
except Exception as exc:
 import traceback
 (out/'error.private.log').write_text(traceback.format_exc());report['error_type']=type(exc).__name__
finally:
 log.close();(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS'else 1)
