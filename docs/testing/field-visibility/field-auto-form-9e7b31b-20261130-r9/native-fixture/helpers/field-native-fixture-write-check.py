import asyncio,json,hashlib
from pathlib import Path
from collections import Counter
from sqlalchemy import text
from app.core.db import get_engine
from app.core.config import get_settings
from app.models.hr import PersonnelProfile
from httpx import AsyncClient

async def snapshot():
 async with get_engine().connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"));result={}
  for name in (await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars():
   assert name.replace('_','').isalnum();rows=(await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars().all()
   if name=='app_user':rows=[{k:v for k,v in row.items() if k not in ['last_login_at','updated_at']} for row in rows]
   result[name]=dict(Counter(hashlib.sha256(json.dumps(row,sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest() for row in rows))
  return result
async def raw_profile(eid):
 table=PersonnelProfile.__tablename__;assert table.replace('_','').isalnum()
 async with get_engine().connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  return await db.scalar(text(f'SELECT to_jsonb(t) FROM "{table}" t WHERE employee_id=:eid'),{'eid':eid})
async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 state=Path('/tmp/field-native-fixture-preparation');assert not (state/'write-check-verification.json').exists();creds=json.loads((state/'login.private.json').read_text());eid=creds['employee_id'];before=await raw_profile(eid)
 async with get_engine().connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));other=await db.scalar(text("SELECT id FROM employee WHERE employee_no='E002'"))
 assert other and other!=eid
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
  r=await c.post('/api/v1/auth/login',json={'username':creds['username'],'password':creds['password']});assert r.status_code==200;c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.get(f'/api/v1/hr/employees/{other}');assert r.status_code==404
  r=await c.put(f'/api/v1/hr/employees/{other}/profile',json={'gender':'女'});assert r.status_code==404
  r=await c.put(f'/api/v1/hr/employees/{eid}/profile',json={'phone':'13900000001'});assert r.status_code==403
  assert await raw_profile(eid)==before
  r=await c.put(f'/api/v1/hr/employees/{eid}/profile',json={'gender':'女'});assert r.status_code==200
  changed=await raw_profile(eid);assert changed['gender']=='女'
  assert {k:v for k,v in changed.items() if k not in ['gender','updated_at']}=={k:v for k,v in before.items() if k not in ['gender','updated_at']}
  r=await c.get(f'/api/v1/hr/employees/{eid}');assert r.status_code==200 and r.json()['profile']['gender']=='女' and r.json()['profile']['phone']=='***'
  r=await c.put(f'/api/v1/hr/employees/{eid}/profile',json={'gender':before['gender']});assert r.status_code==200
  restored=await raw_profile(eid);assert {k:v for k,v in restored.items() if k!='updated_at'}=={k:v for k,v in before.items() if k!='updated_at'}
  await c.post('/api/v1/auth/logout',json={})
 original=json.loads((state/'before.private.json').read_text());after=await snapshot();assert len(after)==106 and all(not(Counter(original[n])-Counter(after[n])) for n in original)
 report=dict(status='PASS',scope='SYNTHETIC_NEW_ACCOUNT_NORMAL_HTTP_WRITE_BOUNDARIES',outside_scope_read_status=404,outside_scope_write_status=404,hidden_phone_write_status=403,non_sensitive_gender_write_status=200,all_other_profile_fields_preserved=True,fixture_gender_restored=True,profile_update_timestamp_may_change=True,all_original_rows_preserved=True,original_tables=106,native_not_yet_verified=True,formal_not_changed=True)
 (state/'write-check-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report));await get_engine().dispose()
asyncio.run(main())
