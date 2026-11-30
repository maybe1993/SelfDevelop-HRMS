from pathlib import Path
import subprocess,json,os
os.umask(0o077)
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9');p=root/'native-approval-20261130'
state=json.loads((p/'prepare.private.json').read_text());fixture=json.loads((root/'native-fixture-private/login.private.json').read_text())
credentials=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text())
prefix=(root/'native-r9-safari-20261130/snapshot-helper.py').read_text().split('async def main():')[0]
body='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 before=await snapshot()
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as admin:
  r=await admin.post('/api/v1/auth/login',json={'username':'setup_admin','password':CREDENTIALS['admin']});assert r.status_code==200
  admin.headers['X-CSRF-Token']=admin.cookies['csrf_token']
  roles=(await admin.get('/api/v1/rbac/roles')).json();role=next(row for row in roles if row['id']==STATE['role_id'])
  assert role['code']=='field_native_approval_1130' and role['field_visibility']=={}
  r=await admin.patch(f"/api/v1/rbac/roles/{STATE['role_id']}",json={'expected_configuration_token':role['configuration_token'],'expected_field_visibility':{},'field_visibility':{'payroll:view_amount':{'approval':'visible'}}});assert r.status_code==200
  await admin.post('/api/v1/auth/logout',json={})
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as worker:
  r=await worker.post('/api/v1/auth/login',json={'username':FIXTURE['username'],'password':FIXTURE['password']});assert r.status_code==200
  worker.headers['X-CSRF-Token']=worker.cookies['csrf_token']
  todo=next(row for row in (await worker.get('/api/v1/my/todo')).json() if row['instance_id']==STATE['pending'])
  assert todo['can_act'] and todo['form']['new_salary']=='9600' and todo['form']['phone']=='***'
  r=await worker.get('/api/v1/payroll/tasks');assert r.status_code==200 and r.json()['amounts_hidden']
  r=await worker.get(f"/api/v1/hr/employees/{FIXTURE['employee_id']}");assert r.status_code==200 and r.json()['profile']['phone']=='***'
  await worker.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(before=before,after=await snapshot()),default=str));await get_engine().dispose()
asyncio.run(main())
'''
code=prefix+'STATE='+repr(state)+'\nFIXTURE='+repr(fixture)+'\nCREDENTIALS='+repr(credentials)+'\n'+body
with (p/'grant.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
v=json.loads((p/'grant.private.json').read_text());changed=[n for n in v['before'] if v['before'][n]!=v['after'][n]];assert set(changed)=={'app_user','role'}
r=dict(status='PASS',scope='SYNTHETIC_APPROVAL_ONLY_FIELD_GRANT',approval_amount_visible_and_can_act=True,contact_and_personnel_fields_still_hidden=True,payroll_page_amounts_still_hidden=True,only_role_and_session_version_changed=True,formal_not_changed=True,native_outcome_not_yet_verified=True)
(p/'grant-verification.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
