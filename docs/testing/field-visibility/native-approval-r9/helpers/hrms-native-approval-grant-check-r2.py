from pathlib import Path
import subprocess,json,os
os.umask(0o077)
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9');p=root/'native-approval-20261130'
state=json.loads((p/'prepare.private.json').read_text());fixture=json.loads((root/'native-fixture-private/login.private.json').read_text())
prefix=(root/'native-r9-safari-20261130/snapshot-helper.py').read_text().split('async def main():')[0]
body='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as worker:
  r=await worker.post('/api/v1/auth/login',json={'username':FIXTURE['username'],'password':FIXTURE['password']});assert r.status_code==200
  worker.headers['X-CSRF-Token']=worker.cookies['csrf_token']
  me=(await worker.get('/api/v1/auth/me')).json();assert me['field_visibility']['payroll:view_amount']=={'approval':'visible'}
  assert 'payroll:calculate' not in me['permissions'] and 'salary:write' not in me['permissions']
  todo=next(row for row in (await worker.get('/api/v1/my/todo')).json() if row['instance_id']==STATE['pending'])
  assert todo['can_act'] and todo['form']['new_salary']=='9600' and todo['form']['phone']=='***'
  r=await worker.get('/api/v1/payroll/tasks');assert r.status_code==200 and isinstance(r.json(),list)
  tasks=r.json();assert all(row.get('amounts_hidden') is True for row in tasks)
  r=await worker.get(f"/api/v1/hr/employees/{FIXTURE['employee_id']}");assert r.status_code==200 and r.json()['profile']['phone']=='***'
  await worker.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(after=await snapshot(),task_count=len(tasks)),default=str));await get_engine().dispose()
asyncio.run(main())
'''
with (p/'grant-postcheck-r2.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=prefix+'STATE='+repr(state)+'\nFIXTURE='+repr(fixture)+'\n'+body,text=True,stdout=out,check=True)
v=json.loads((p/'grant-postcheck-r2.private.json').read_text());changed=[n for n in state['after'] if state['after'][n]!=v['after'][n]];assert set(changed)=={'app_user','role'}
r=dict(status='PASS',scope='SYNTHETIC_APPROVAL_ONLY_FIELD_GRANT_POSTCHECK',approval_amount_visible_and_can_act=True,contact_and_personnel_fields_still_hidden=True,payroll_amount_context_not_granted=True,payroll_write_permissions_not_added=True,visible_payroll_task_rows=v['task_count'],empty_task_list_not_nonempty_amount_proof=v['task_count']==0,only_role_and_session_version_changed=True,formal_not_changed=True,native_outcome_not_yet_verified=True)
(p/'grant-verification-r2.json').write_text(json.dumps(r,indent=2)+'\n')
(p/'grant-r1-failure-summary.json').write_text(json.dumps(dict(status='FAIL',scope='POSTCHECK_RESPONSE_SHAPE_ONLY',reason='Expected payroll tasks object but endpoint returns list',role_grant_completed=True,no_second_grant_performed=True),indent=2)+'\n');print(json.dumps(r))
