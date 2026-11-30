import asyncio,json,secrets,string,hashlib,os
os.umask(0o077)
from collections import Counter
from pathlib import Path
from sqlalchemy import text
from httpx import AsyncClient
from app.core.config import get_settings
from app.core.db import get_engine

async def snapshot():
 engine=get_engine()
 async with engine.connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  result={}
  for name in (await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars():
   assert name.replace('_','').isalnum()
   rows=(await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars().all()
   if name=='app_user':rows=[{k:v for k,v in row.items() if k not in ['last_login_at','updated_at']} for row in rows]
   hashes=[hashlib.sha256(json.dumps(row,sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest() for row in rows]
   result[name]=dict(Counter(hashes))
 return result

async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 state=Path('/tmp/field-native-fixture-preparation');state.mkdir(mode=0o700)
 before=await snapshot();(state/'before.private.json').write_text(json.dumps(before));assert len(before)==106
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
  r=await c.post('/api/v1/auth/login',json={'username':'setup_admin','password':ADMIN_PASSWORD});assert r.status_code==200
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.get('/api/v1/employees',params={'keyword':'E002','page_size':200});assert r.status_code==200
  original=[e for e in r.json()['items'] if e['employee_no']=='E002'];assert len(original)==1
  r=await c.post('/api/v1/hr/employees',json={'employee_no':'FIELD1130','name':'合成字段核对员工','hire_date':'2026-11-01','department_id':original[0]['department_id'],'phone':'13800000000','id_card':'DEMO-ID-FIELD-1130'});assert r.status_code==201;eid=r.json()['id']
  r=await c.put(f'/api/v1/hr/employees/{eid}/profile',json={'gender':'男','birth_date':'1990-01-01','email':'field-check@example.invalid','address':'合成测试地址','emergency_contact':'合成联系人','emergency_phone':'13900000000','previous_employer':'合成过往单位','remark':'仅用于角色显示测试的合成资料'});assert r.status_code==200
  r=await c.post('/api/v1/rbac/roles',json={'code':'field_native_profile_1130','name':'合成档案权限核对','data_scope_type':'self','permission_codes':['portal:access','employee:read','employee:write','attendance:read','payroll:read']});assert r.status_code==201;rid=r.json()['id']
  r=await c.get('/api/v1/rbac/roles');assert r.status_code==200;role=next(x for x in r.json() if x['id']==rid);assert role['field_visibility']=={}
  initial=''.join(secrets.choice(string.ascii_letters+string.digits) for _ in range(32));password=''.join(secrets.choice(string.ascii_letters+string.digits) for _ in range(32))
  r=await c.post('/api/v1/rbac/users',json={'username':'FIELD1130','password':initial,'employee_id':eid,'role_ids':[rid],'expected_role_tokens':{str(rid):role['configuration_token']}});assert r.status_code==201;uid=r.json()['id']
  await c.post('/api/v1/auth/logout',json={})
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
  r=await c.post('/api/v1/auth/login',json={'username':'FIELD1130','password':initial});assert r.status_code==200 and r.json()['must_change_password']
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.post('/api/v1/auth/change-password',json={'old_password':initial,'new_password':password});assert r.status_code==200
  r=await c.post('/api/v1/auth/login',json={'username':'FIELD1130','password':password});assert r.status_code==200 and not r.json()['must_change_password']
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.get('/api/v1/auth/me');assert r.status_code==200 and r.json()['field_visibility']=={} and not r.json()['is_super']
  r=await c.get(f'/api/v1/hr/employees/{eid}');assert r.status_code==200;detail=r.json();assert detail['hire_date']=='***'
  assert all(detail['profile'][name]=='***' for name in ['phone','id_card_masked','email','birth_date','remark','previous_employer'])
  r=await c.get('/api/v1/employees',params={'page_size':200});assert r.status_code==200 and r.json()['total']==1 and r.json()['items'][0]['id']==eid
  await c.post('/api/v1/auth/logout',json={})
 (state/'login.private.json').write_text(json.dumps(dict(username='FIELD1130',password=password,user_id=uid,employee_id=eid,role_id=rid)))
 after=await snapshot();(state/'after.private.json').write_text(json.dumps(after));assert set(before)==set(after)
 assert all(not(Counter(before[n])-Counter(after[n])) for n in before)
 report=dict(status='PASS',scope='SYNTHETIC_NEW_ROLE_NEW_ACCOUNT_PREPARATION_ONLY',tables_checked=106,all_original_rows_preserved=True,login_timestamps_excluded=True,new_employee=1,new_profile=1,new_role=1,new_user=1,new_user_normal_api_login=True,first_password_change_via_api_only=True,not_browser_password_acceptance=True,nonempty_personnel_fields_hidden=True,new_account_scope_self_only=True,role_policy_default_empty=True,formal_not_changed=True,native_not_yet_verified=True)
 (state/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
 await get_engine().dispose()
asyncio.run(main())
