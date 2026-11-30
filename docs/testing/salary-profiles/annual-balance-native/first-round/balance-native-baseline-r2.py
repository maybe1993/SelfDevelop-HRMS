"""只读取隔离实操库，逐行保留原字段指纹供新增资料后的核对。"""
from pathlib import Path
import subprocess,json,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/annual-balance-api-4785fcd-20261130-r4/native-preparation-r2')
p.mkdir(mode=0o700)
code='''import asyncio,json,hashlib,collections
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 engine=get_engine();result={}
 async with engine.connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  names=list((await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars())
  for name in names:
   assert name.replace('_','').isalnum()
   fields=list((await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"),{'name':name})).scalars())
   dropped=set(fields)&({'last_login_at','last_login_ip','updated_at'} if name=='app_user' else set())
   kept=[k for k in fields if k not in dropped]
   rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
   counts=collections.Counter(hashlib.sha256(json.dumps({k:r[k] for k in kept},sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest() for r in rows)
   result[name]=dict(fields=kept,excluded_login_fields=sorted(dropped),count=len(rows),row_fingerprints=dict(sorted(counts.items())))
  print(json.dumps(result))
 await engine.dispose()
asyncio.run(main())'''
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,capture_output=True)
if r.returncode:
 (p/'error.private.log').write_text(r.stderr);raise RuntimeError('隔离资料基线核对未完成')
state=json.loads(r.stdout);assert len(state)==109
target=p/'before-row-fingerprints.json';assert not target.exists();target.write_text(json.dumps(state,indent=2)+'\n')
report=dict(status='PASS',scope='SYNTHETIC_PRE_NATIVE_ROW_BASELINE_ONLY',tables=len(state),rows=sum(v['count'] for v in state.values()),
 fields_checked_per_table=True,only_login_derived_timestamps_and_ip_excluded=True,app_user_excluded_fields=state['app_user']['excluded_login_fields'],new_annual_tables_empty=all(state[n]['count']==0 for n in ['payroll_annual_plan','payroll_annual_record','payroll_annual_balance_event']),
 not_native_acceptance=True,not_a_restore_test=True,formal_not_changed=True)
assert report['new_annual_tables_empty']
(p/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
