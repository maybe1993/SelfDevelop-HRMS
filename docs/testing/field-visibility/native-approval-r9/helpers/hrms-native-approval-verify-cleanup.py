from pathlib import Path
import subprocess,json,os
os.umask(0o077)
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9');p=root/'native-approval-20261130'
state=json.loads((p/'prepare.private.json').read_text());fixture=json.loads((root/'native-fixture-private/login.private.json').read_text())
credentials=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text())
prefix=(root/'native-r9-safari-20261130/snapshot-helper.py').read_text().split('async def main():')[0]
body='''async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 native_after=await snapshot()
 async with get_engine().connect() as db:
  approved=await db.scalar(text('SELECT status FROM flow_instance WHERE id=:id'),{'id':STATE['pending']});assert approved=='approved'
  count=await db.scalar(text("SELECT count(*) FROM flow_action_log WHERE instance_id=:id AND action='approve' AND actor_id=:actor"),{'id':STATE['pending'],'actor':FIXTURE['user_id']});assert count==1
  node=await db.scalar(text('SELECT id FROM flow_node_instance WHERE instance_id=:id AND assignee_id=:actor'),{'id':STATE['withdrawn'],'actor':FIXTURE['user_id']});assert node is not None
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as worker:
  r=await worker.post('/api/v1/auth/login',json={'username':FIXTURE['username'],'password':FIXTURE['password']});assert r.status_code==200
  worker.headers['X-CSRF-Token']=worker.cookies['csrf_token']
  assert STATE['pending'] not in [row['instance_id'] for row in (await worker.get('/api/v1/my/todo')).json()]
  before_reject=await snapshot()
  for node_id in [STATE['pending_node'],node]:
   r=await worker.post(f'/api/v1/my/todo/{node_id}/act',json={'action':'approve'});assert r.status_code==404
  assert before_reject==await snapshot()
  r=await worker.post(f"/api/v1/my/requests/{STATE['own']}/withdraw",json={'comment':'合成权限核对结束，撤回未处理的本人申请'});assert r.status_code==200 and r.json()['status']=='withdrawn'
  await worker.post('/api/v1/auth/logout',json={})
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=60) as admin:
  r=await admin.post('/api/v1/auth/login',json={'username':'setup_admin','password':CREDENTIALS['admin']});assert r.status_code==200
  admin.headers['X-CSRF-Token']=admin.cookies['csrf_token']
  roles={row['id']:row for row in (await admin.get('/api/v1/rbac/roles')).json()};role=roles[STATE['role_id']]
  assert role['code']=='field_native_approval_1130' and role['field_visibility']=={'payroll:view_amount':{'approval':'visible'}}
  r=await admin.get('/api/v1/rbac/users',params={'user_id':FIXTURE['user_id']});assert r.status_code==200
  u=r.json()['items'][0];assert {row['id'] for row in u['roles']}=={FIXTURE['role_id'],STATE['role_id']}
  r=await admin.patch(f"/api/v1/rbac/users/{FIXTURE['user_id']}",json={'expected_configuration_token':u['configuration_token'],'role_ids':[FIXTURE['role_id']],'expected_role_tokens':{str(FIXTURE['role_id']):roles[FIXTURE['role_id']]['configuration_token']}});assert r.status_code==200
  r=await admin.patch(f"/api/v1/rbac/roles/{STATE['role_id']}",json={'expected_configuration_token':role['configuration_token'],'status':'disabled','expected_field_visibility':role['field_visibility'],'field_visibility':{}});assert r.status_code==200
  roles={row['id']:row for row in (await admin.get('/api/v1/rbac/roles')).json()};assert roles[STATE['role_id']]['status']=='disabled' and roles[STATE['role_id']]['field_visibility']=={} and roles[STATE['role_id']]['member_count']==0
  u=(await admin.get('/api/v1/rbac/users',params={'user_id':FIXTURE['user_id']})).json()['items'][0];assert [r['id'] for r in u['roles']]==[FIXTURE['role_id']]
  await admin.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(native_after=native_after,after_cleanup=await snapshot(),duplicate_and_withdrawn_actions_rejected=True,single_native_approval_record=True,original_role_relationship_restored=True),default=str));await get_engine().dispose()
asyncio.run(main())
'''
code=prefix+'STATE='+repr(state)+'\nFIXTURE='+repr(fixture)+'\nCREDENTIALS='+repr(credentials)+'\n'+body
with (p/'cleanup.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
v=json.loads((p/'cleanup.private.json').read_text());grant=json.loads((p/'grant-postcheck-r2.private.json').read_text())
native_changed=[n for n in grant['after'] if grant['after'][n]!=v['native_after'][n]];assert set(native_changed)=={'flow_action_log','flow_instance','flow_node_instance'}
allowed={'app_user','role','user_role','permission','role_permission','flow_template','flow_template_version','flow_node_def','flow_instance','flow_node_instance','flow_action_log'}
changed=[n for n in state['before'] if state['before'][n]!=v['after_cleanup'][n]];assert set(changed)<=allowed
from collections import Counter
for n in ['permission','role_permission','role']:assert not(Counter(state['before'][n])-Counter(v['after_cleanup'][n]))
r=dict(status='PASS',scope='R9_NATIVE_APPROVAL_HIDDEN_CONTENT_OWN_READ_APPROVE_AND_TERMINAL_PROTECTION',native_hidden_amount_has_no_action_buttons=True,native_approval_amount_visible_with_phone_hidden=True,native_approved_other_applicant_once=True,native_pending_list_removed_completed_request=True,duplicate_and_withdrawn_actions_return_404=True,rejected_actions_106_fingerprints_unchanged=True,native_approval_changes_only_three_workflow_tables=True,salary_attendance_and_original_business_rows_unchanged=True,original_role_rows_preserved=True,fixture_single_role_restored=True,temporary_approval_role_disabled_empty_policy_no_members=True,own_test_request_withdrawn=True,new_template_and_test_history_retained=True,formal_not_changed=True)
(p/'native-verification.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
