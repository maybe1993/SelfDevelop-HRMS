from pathlib import Path
import subprocess,json,sys,os
os.umask(0o077)
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9')
p=root/'native-multirole-20261130';p.mkdir(mode=0o700,exist_ok=True)
mode=sys.argv[1];assert mode in ['prepare','disable','restore']
fixture=json.loads((root/'native-fixture-private/login.private.json').read_text())
password=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text())['admin']
prefix=(root/'native-r9-safari-20261130/snapshot-helper.py').read_text().split('async def main():')[0]
state=json.loads((p/'prepare.private.json').read_text()) if mode!='prepare' else {}
body='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 before=await snapshot()
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
  r=await c.post('/api/v1/auth/login',json={'username':'setup_admin','password':PASSWORD});assert r.status_code==200
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  async def roles():
   r=await c.get('/api/v1/rbac/roles');assert r.status_code==200;return {row['id']:row for row in r.json()}
  async def user():
   r=await c.get('/api/v1/rbac/users',params={'user_id':FIXTURE['user_id']});assert r.status_code==200 and r.json()['total']==1;return r.json()['items'][0]
  original=await roles();u=await user();base_role=original[FIXTURE['role_id']]
  assert base_role['code']=='field_native_profile_1130' and base_role['field_visibility']=={} and base_role['data_scope_type']=='self'
  assert u['username']=='FIELD1130' and u['employee_id']==FIXTURE['employee_id']
  if MODE=='prepare':
   assert [row['id'] for row in u['roles']]==[FIXTURE['role_id']]
   policy={'employee:view_contact':{'personnel':'visible'},'employee:view_identity':{'personnel':'masked'}}
   r=await c.post('/api/v1/rbac/roles',json={'code':'field_native_multi_1130','name':'合成多角色显示核对','data_scope_type':'self','permission_codes':[],'field_visibility':policy});assert r.status_code==201
   extra=r.json()['id'];now=await roles();chosen=[FIXTURE['role_id'],extra]
   r=await c.patch(f"/api/v1/rbac/users/{FIXTURE['user_id']}",json={'expected_configuration_token':u['configuration_token'],'role_ids':chosen,'expected_role_tokens':{str(rid):now[rid]['configuration_token'] for rid in chosen}});assert r.status_code==200
  else:
   extra=STATE['extra_role_id'];now=original
   assert original[extra]['code']=='field_native_multi_1130'
   if MODE=='disable':
    assert original[extra]['status']=='active'
    r=await c.patch(f'/api/v1/rbac/roles/{extra}',json={'expected_configuration_token':original[extra]['configuration_token'],'status':'disabled'});assert r.status_code==200
   else:
    assert original[extra]['status']=='disabled'
    chosen=[FIXTURE['role_id']]
    r=await c.patch(f"/api/v1/rbac/users/{FIXTURE['user_id']}",json={'expected_configuration_token':u['configuration_token'],'role_ids':chosen,'expected_role_tokens':{str(rid):now[rid]['configuration_token'] for rid in chosen}});assert r.status_code==200
    restored=await user();assert [row['id'] for row in restored['roles']]==chosen
  await c.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(extra_role_id=extra,before=before,after=await snapshot(),profile=await raw_profile(FIXTURE['employee_id'])),default=str))
 await get_engine().dispose()
asyncio.run(main())
'''
code=prefix+'PASSWORD='+repr(password)+'\nFIXTURE='+repr(fixture)+'\nSTATE='+repr(state)+'\nMODE='+repr(mode)+'\n'+body
with (p/(mode+'-r2.private.json')).open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
v=json.loads((p/(mode+'-r2.private.json')).read_text());changed=[n for n in v['before'] if v['before'][n]!=v['after'][n]]
assert set(changed)<= {'role','app_user','user_role'}
r=dict(status='PASS',scope='SYNTHETIC_MULTIPLE_ROLES_'+mode.upper(),only_fixture_role_and_account_relationship_changes=True,changed_table_names=changed,other_tables_unchanged=106-len(changed),formal_not_changed=True,native_outcome_not_yet_verified=True)
(p/(mode+'-verification.json')).write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
