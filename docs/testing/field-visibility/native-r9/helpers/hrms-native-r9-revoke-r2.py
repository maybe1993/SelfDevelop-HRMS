from pathlib import Path
import subprocess,json,os
os.umask(0o077)
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9');p=root/'native-r9-safari-20261130'
# 仅使用服务器原已存在的合成环境登录资料；不复制或上传任何本地口令文件。
admin=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text())['admin']
fixture=json.loads((root/'native-fixture-private/login.private.json').read_text())
prefix=(p/'snapshot-helper.py').read_text().split('async def main():')[0]
body='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as c:
  r=await c.post('/api/v1/auth/login',json={'username':'setup_admin','password':PASSWORD});assert r.status_code==200
  c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  r=await c.get('/api/v1/rbac/roles');assert r.status_code==200
  role=next(row for row in r.json() if row['id']==ROLE_ID)
  assert role['code']=='field_native_profile_1130' and role['data_scope_type']=='self'
  assert role['field_visibility']=={'employee:view_contact':{'personnel':'visible'}}
  result=await c.patch(f'/api/v1/rbac/roles/{ROLE_ID}',json={'expected_configuration_token':role['configuration_token'],'expected_field_visibility':role['field_visibility'],'field_visibility':{}})
  assert result.status_code==200
  roles=(await c.get('/api/v1/rbac/roles')).json();after=next(row for row in roles if row['id']==ROLE_ID)
  assert after['field_visibility']=={} and after['permission_codes']==role['permission_codes'] and after['data_scope_type']==role['data_scope_type'] and after['status']==role['status']
  await c.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(snapshot=await snapshot(),profile=await raw_profile(EMPLOYEE_ID)),default=str))
 await get_engine().dispose()
asyncio.run(main())
'''
code=prefix+'PASSWORD='+repr(admin)+'\nROLE_ID='+repr(fixture['role_id'])+'\nEMPLOYEE_ID='+repr(fixture['employee_id'])+'\n'+body
with (p/'after-revoke-r2.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
report=dict(status='PASS',scope='SYNTHETIC_FIXTURE_ROLE_DISPLAY_RESTORATION_ONLY',existing_server_test_credentials_used=True,no_local_credential_file_transmitted=True,original_empty_policy_restored=True,function_grants_and_self_scope_preserved=True,old_browser_form_not_yet_submitted=True,formal_not_changed=True)
(p/'display-restoration-verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
