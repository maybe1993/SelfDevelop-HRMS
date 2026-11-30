from pathlib import Path
import subprocess,json,os
os.umask(0o077)
root=Path('/opt/hrms-release-backups/field-auto-form-9e7b31b-20261130-r9')
p=root/'native-approval-20261130';p.mkdir(mode=0o700,exist_ok=True)
fixture=json.loads((root/'native-fixture-private/login.private.json').read_text())
credentials=json.loads(Path('/opt/hrms-release-backups/closing-form-59be558-20261129-r3/demo-login.private.json').read_text())
prefix=(root/'native-r9-safari-20261130/snapshot-helper.py').read_text().split('async def main():')[0]
body='''from contextlib import AsyncExitStack
from uuid import uuid4
async def main():
 assert get_settings().DATABASE_URL.endswith('/mk_select_demo')
 before=await snapshot()
 async with AsyncExitStack() as stack:
  async def login(username,password):
   c=await stack.enter_async_context(AsyncClient(base_url='http://api:8000',headers={'Origin':'http://api:8000'},timeout=60))
   r=await c.post('/api/v1/auth/login',json={'username':username,'password':password});assert r.status_code==200
   c.headers['X-CSRF-Token']=c.cookies['csrf_token'];return c
  admin=await login('setup_admin',CREDENTIALS['admin'])
  templates=await admin.get('/api/v1/flow/templates');assert templates.status_code==200
  assert not any(row['business_type']=='salary_adjust' for row in templates.json())
  roles=(await admin.get('/api/v1/rbac/roles')).json();original=next(r for r in roles if r['id']==FIXTURE['role_id'])
  assert original['field_visibility']=={} and original['data_scope_type']=='self'
  r=await admin.get('/api/v1/rbac/users',params={'user_id':FIXTURE['user_id']});assert r.status_code==200 and r.json()['total']==1
  u=r.json()['items'][0];assert [r['id'] for r in u['roles']]==[FIXTURE['role_id']]
  r=await admin.post('/api/v1/rbac/roles',json={'code':'field_native_approval_1130','name':'合成审批内容核对','data_scope_type':'self','permission_codes':['portal:access','flow:read']});assert r.status_code==201
  role_id=r.json()['id'];roles={r['id']:r for r in (await admin.get('/api/v1/rbac/roles')).json()};chosen=[FIXTURE['role_id'],role_id]
  r=await admin.patch(f"/api/v1/rbac/users/{FIXTURE['user_id']}",json={'expected_configuration_token':u['configuration_token'],'role_ids':chosen,'expected_role_tokens':{str(rid):roles[rid]['configuration_token'] for rid in chosen}});assert r.status_code==200
  definition={'nodes':[{'id':'review','name':'合成经办审核','type':'approval','approver_rule':{'type':'specified_user','user_ids':[FIXTURE['user_id']]}},{'id':'end','name':'结束','type':'end'}],'config':{'auto_pass_same_person':False,'auto_pass_approved':False}}
  r=await admin.post('/api/v1/flow/templates',json={'business_type':'salary_adjust','name':'合成审批内容显示核对','definition':definition});assert r.status_code==201
  template_id=r.json()['id'];r=await admin.post(f'/api/v1/flow/templates/{template_id}/publish',json={});assert r.status_code==200
  applicant=await login('E002',CREDENTIALS['E002']);worker=await login(FIXTURE['username'],FIXTURE['password'])
  async def create(client,title,amount):
   r=await client.post('/api/v1/my/requests',json={'request_type':'salary_adjust','title':title,'detail':{'new_salary':amount,'phone':'13800000000','note':'仅用于合成审批显示核对'},'request_id':str(uuid4())});assert r.status_code==201 and r.json()['status']=='pending';return r.json()['instance_id']
  pending=await create(applicant,'合成金额权限核对9600','9600')
  withdrawn=await create(applicant,'合成撤回权限核对9600','9600')
  r=await applicant.post(f'/api/v1/my/requests/{withdrawn}/withdraw',json={'comment':'合成状态保护核对'});assert r.status_code==200 and r.json()['status']=='withdrawn'
  own=await create(worker,'合成本人内容核对9700','9700')
  todos=(await worker.get('/api/v1/my/todo')).json();target=next(row for row in todos if row['instance_id']==pending)
  assert not target['can_act'] and target['form']['new_salary']=='***' and target['form']['title']=='***'
  assert withdrawn not in [row['instance_id'] for row in todos]
  mine=await worker.get(f'/api/v1/my/requests/{own}');assert mine.status_code==200 and mine.json()['form']['new_salary']=='9700'
  assert (await worker.get(f'/api/v1/my/requests/{pending}')).status_code==404
  for c in [admin,applicant,worker]:await c.post('/api/v1/auth/logout',json={})
 print(json.dumps(dict(before=before,after=await snapshot(),role_id=role_id,template_id=template_id,pending=pending,pending_node=target['node_id'],withdrawn=withdrawn,own=own),default=str))
 await get_engine().dispose()
asyncio.run(main())
'''
code=prefix+'FIXTURE='+repr(fixture)+'\nCREDENTIALS='+repr(credentials)+'\n'+body
with (p/'prepare.private.json').open('x') as out:
 subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,stdout=out,check=True)
v=json.loads((p/'prepare.private.json').read_text());changed=[n for n in v['before'] if v['before'][n]!=v['after'][n]]
allowed={'app_user','role','user_role','flow_template','flow_template_version','flow_node_def','flow_instance','flow_node_instance','flow_action_log'}
assert set(changed)<=allowed
r=dict(status='PASS',scope='SYNTHETIC_APPROVAL_NATIVE_PREPARATION_ONLY',hidden_assigned_salary_cannot_act=True,own_request_amount_readable=True,withdrawn_not_in_pending=True,foreign_personal_request_denied=True,no_old_templates_modified=True,changed_table_names=changed,formal_not_changed=True,native_not_yet_verified=True)
(p/'prepare-verification.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r))
