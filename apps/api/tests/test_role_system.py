from tests.rbac_client import patch_role, patch_user, post_account
"""角色配置、真实登录、停用及各模块权限回归；只用隔离资料。"""
import ast
from pathlib import Path
import secrets
import pytest
from sqlalchemy import select, func
from app.api.deps import get_current_principal
from app.main import app
from app.models.system import User, UserRole, Role
from app.services.permissions import Principal
from tests.test_hs01_scope import sample
from tests.test_hs01_training import training_sample, MATRIX

@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices', MATRIX)
async def test_training_count_obeys_same_employee_scope(training_sample, scope, indices):
    s = training_sample
    s.set_scope(scope, [s.departments[1].id] if scope == 'dept_custom' else [])
    r = await s.client.get('/api/v1/training/plans')
    assert r.status_code == 200
    assert next(p for p in r.json() if p['id'] == s.plan.id)['enrolled'] == len(indices)

@pytest.mark.asyncio
async def test_department_requires_function_permission(sample):
    s = sample
    s.set_scope('company', permissions=frozenset())
    assert (await s.client.get('/api/v1/departments')).status_code == 403
    s.set_scope('company', permissions=frozenset({'department:read'}))
    assert len((await s.client.get('/api/v1/departments')).json()) == 3

@pytest.mark.asyncio
async def test_role_admin_options_do_not_require_hr_permissions(sample):
    s = sample
    s.set_scope('self', permissions=frozenset({'system:rbac'}))
    assert (await s.client.get('/api/v1/hr/roster')).status_code == 403
    assert (await s.client.get('/api/v1/departments')).status_code == 403
    r = await s.client.get('/api/v1/rbac/employees', params={'page_size': 2})
    assert r.status_code == 200 and r.json()['total'] == 5 and len(r.json()['items']) == 2
    last = await s.client.get('/api/v1/rbac/employees', params={'page_size': 2, 'page': 3})
    assert last.json()['items'][0]['id'] == s.people[-1].id
    assert len((await s.client.get('/api/v1/rbac/departments')).json()) == 3
    s.set_scope('company', permissions=frozenset())
    for path in ['employees', 'departments', 'permissions', 'roles', 'users']:
        assert (await s.client.get('/api/v1/rbac/' + path)).status_code == 403

async def create_role(s, permissions, scope='self'):
    r = await s.client.post('/api/v1/rbac/roles', json={'code':'role_'+secrets.token_hex(6), 'name':'隔离配置角色', 'permission_codes':permissions,'data_scope_type':scope})
    assert r.status_code == 201, r.text
    return r.json()['id']


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,expected', [('company', True), ('dept', False), ('self', False)])
async def test_real_login_reports_company_scope_and_password_change_blocks_it(sample, scope, expected):
    s=sample;s.set_scope('company',superuser=True)
    rid=await create_role(s,['attendance:write'],scope)
    password=secrets.token_hex(12)
    response=await post_account(s.client, '/api/v1/rbac/users', dict(
        username='scope_'+secrets.token_hex(6),password=password,employee_id=s.people[0].id,role_ids=[rid]))
    assert response.status_code==201,response.text
    user=await s.db.get(User,response.json()['id'])
    app.dependency_overrides.pop(get_current_principal)
    async def login():
        response=await s.client.post('/api/v1/auth/login',json=dict(username=user.username,password=password))
        assert response.status_code==200,response.text
        s.session_ids=getattr(s,'session_ids',[])+[s.client.cookies.get('session_id')]
        return (await s.client.get('/api/v1/auth/me')).json()
    assert (await login())['data_scope_unrestricted'] is False
    user.must_change_password=False;await s.db.flush()
    me=await login()
    assert me['data_scope_unrestricted'] is expected and me['is_super'] is False

@pytest.mark.asyncio
async def test_combined_role_save_is_atomic(sample):
    s=sample; s.set_scope('company', superuser=True)
    rid = await create_role(s, ['employee:read'])
    r=await patch_role(s.client, rid, {'data_scope_type':'company','permission_codes':['not:registered'],'name':'不应保存'})
    assert r.status_code==404
    rows=(await s.client.get('/api/v1/rbac/roles')).json(); row=next(r for r in rows if r['id']==rid)
    assert row['name']=='隔离配置角色' and row['data_scope_type']=='self' and row['permission_codes']==['employee:read']
    r=await patch_role(s.client, rid, {'data_scope_type':'dept_custom','department_ids':[s.departments[1].id],'permission_codes':['insurance:read','training:read']})
    assert r.status_code==200
    row=next(r for r in (await s.client.get('/api/v1/rbac/roles')).json() if r['id']==rid)
    assert row['department_ids']==[s.departments[1].id] and set(row['permission_codes'])=={'insurance:read','training:read'}

@pytest.mark.asyncio
async def test_batch_accounts_receive_only_selected_roles_and_preserve_existing(sample):
    s=sample;s.set_scope('company',superuser=True)
    rid=await create_role(s,['portal:access','training:read'])
    r=await post_account(s.client, '/api/v1/rbac/users/match-employees', {'password':secrets.token_hex(12),'role_ids':[rid]})
    assert r.status_code==200 and r.json()['created']==5
    users=(await s.db.execute(select(User))).scalars().all()
    for user in users:
        assert user.must_change_password and set((await s.db.execute(select(UserRole.role_id).where(UserRole.user_id==user.id))).scalars())=={rid}
    r=await post_account(s.client, '/api/v1/rbac/users/match-employees', {'password':secrets.token_hex(12),'role_ids':[]})
    assert r.json()['created']==0 and r.json()['skipped']==5
    assert (await s.db.execute(select(func.count(UserRole.id)))).scalar_one()==5

@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['create','update','batch'])
async def test_disabled_roles_cannot_be_assigned(sample,operation):
    s=sample;s.set_scope('company',superuser=True)
    rid=await create_role(s,['employee:read'])
    assert (await patch_role(s.client, rid, {'status':'disabled'})).status_code==200
    password=secrets.token_hex(12)
    user=User(username='isolated_'+secrets.token_hex(6),password_hash='not-a-credential',must_change_password=True);s.db.add(user);await s.db.flush()
    if operation=='batch':r=await post_account(s.client, '/api/v1/rbac/users/match-employees', {'password':password,'role_ids':[rid]})
    elif operation=='create':r=await post_account(s.client, '/api/v1/rbac/users', {'username':'new_'+secrets.token_hex(6),'password':password,'role_ids':[rid]})
    else:r=await patch_user(s.client, user.id, {'role_ids':[rid]})
    assert r.status_code==404
    assert (await s.db.execute(select(func.count(UserRole.id)))).scalar_one()==0

@pytest.mark.asyncio
async def test_new_account_role_changes_and_disabled_role_revoke_real_login(sample):
    s=sample;s.set_scope('company',superuser=True)
    rid=await create_role(s,['employee:read'],'self')
    extra=await create_role(s,['insurance:read'],'dept')
    password=secrets.token_hex(12)
    r=await post_account(s.client, '/api/v1/rbac/users', {'username':'role_'+secrets.token_hex(6),'password':password,'employee_id':s.people[0].id,'role_ids':[rid,extra]})
    assert r.status_code==201
    user=await s.db.get(User,r.json()['id']);assert user.must_change_password
    # 仅测试准备：跳过本轮不涉及的首次改密页面，口令已由正式建号接口保存。
    user.must_change_password=False;await s.db.flush()
    app.dependency_overrides.pop(get_current_principal)
    async def login():
        r=await s.client.post('/api/v1/auth/login',json={'username':user.username,'password':password});assert r.status_code==200,r.text
        s.session_ids=getattr(s,'session_ids',[])+[s.client.cookies.get('session_id')]
        s.client.headers['X-CSRF-Token']=s.client.cookies.get('csrf_token')
        return (await s.client.get('/api/v1/auth/me')).json()
    me=await login();assert not me['is_super'] and not me['data_scope_unrestricted'] and set(me['permissions'])=={'employee:read','insurance:read'}
    r=await s.client.get('/api/v1/employees');assert {v['id'] for v in r.json()['items']}=={s.people[i].id for i in [0,1]}
    assert (await s.client.put(f'/api/v1/hr/employees/{s.people[0].id}/profile',json={'phone':'13800000000'})).status_code == 403
    from tests.trusted_attendance_client import register_trusted_override
    def configured_role_admin():
        return Principal(1,'isolated-admin',None,is_super=True)
    register_trusted_override(s.client, configured_role_admin)
    app.dependency_overrides[get_current_principal]=configured_role_admin
    assert (await patch_role(s.client, extra, {'status':'disabled'})).status_code==200
    app.dependency_overrides.pop(get_current_principal)
    assert (await s.client.get('/api/v1/employees')).status_code==401
    me=await login();assert me['permissions']==['employee:read']
    assert {v['id'] for v in (await s.client.get('/api/v1/employees')).json()['items']}=={s.people[0].id}
    assert (await s.client.get('/api/v1/insurance/enrollments')).status_code==403
    def configured_user_admin():
        return Principal(1,'isolated-admin',None,is_super=True)
    register_trusted_override(s.client, configured_user_admin)
    app.dependency_overrides[get_current_principal]=configured_user_admin
    assert (await patch_user(s.client, user.id, {'role_ids':[]})).status_code==200
    app.dependency_overrides.pop(get_current_principal)
    assert (await s.client.get('/api/v1/employees')).status_code==401
    assert (await login())['permissions']==[]
    assert (await s.client.get('/api/v1/employees')).status_code==403


def test_every_checked_permission_can_be_configured_in_catalog():
    from app.api.rbac import CATALOG_CODES
    for path in Path('app').rglob('*.py'):
        tree=ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='has_permission' and node.args and isinstance(node.args[0],ast.Constant):
                assert node.args[0].value in CATALOG_CODES, (path,node.args[0].value)

@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['profile','contract','insurance','training','flow','department','calculate','lock','adjust','payslip','role','account'])
async def test_readonly_cannot_write_across_modules(sample, operation):
    from app.models.hr import PersonnelProfile
    s=sample
    reads=frozenset({'employee:read','department:read','payroll:read','insurance:read','training:read','flow:read'})
    s.set_scope('company', permissions=reads)
    jobs={
      'profile':('PUT',f'/hr/employees/{s.people[0].id}/profile',{'phone':'13800000000'}),
      'contract':('POST',f'/hr/contracts?employee_id={s.people[0].id}',{'contract_no':'never-save','start_date':'2026-11-27'}),
      'insurance':('POST','/insurance/enrollments',{'employee_id':s.people[0].id,'policy_id':1,'effective_from':'2026-11-27','declared_base':'10000'}),
      'training':('POST','/training/courses',{'code':'never-save','name':'不应创建'}),
      'flow':('POST','/flow/templates',{'business_type':'leave','name':'不应创建','definition':{'nodes':[]}}),
      'department':('POST','/departments',{'code':'never-save','name':'不应创建'}),
      'calculate':('POST','/payroll/calculate',{'period':'2026-11','scheme_id':s.scheme.id,'employee_ids':[s.people[0].id]}),
      'lock':('POST',f'/payroll/tasks/{s.tasks[0].id}/lock',{}),
      'adjust':('POST',f'/payroll/details/{s.details[0].id}/adjustments',{'adjust_type':'supplement','amount':'10','reason':'不应保存'}),
      'payslip':('POST',f'/payroll/details/{s.details[0].id}/payslip',{}),
      'role':('POST','/rbac/roles',{'code':'never_save','name':'不应创建'}),
      'account':('POST','/rbac/users',{'username':'never-save','password':secrets.token_hex(12)}),
    }
    method,path,body=jobs[operation]
    r=await s.client.request(method,'/api/v1'+path,json=body)
    assert r.status_code==403,(operation,r.status_code,r.text)
    assert (await s.db.execute(select(func.count(PersonnelProfile.id)))).scalar_one()==0
    assert (await s.db.execute(select(func.count(User.id)))).scalar_one()==0
    assert (await s.db.execute(select(func.count(Role.id)))).scalar_one()==0

@pytest.mark.asyncio
@pytest.mark.parametrize('purpose,permission', [('insurance','insurance:write'),('training','training:write'),('payroll','payroll:calculate'),('attendance','attendance:write'),('leave','leave:write')])
async def test_staff_choices_use_module_permission_and_same_employee_scope(sample,purpose,permission):
    s=sample;s.set_scope('dept',permissions=frozenset({permission}))
    assert (await s.client.get('/api/v1/hr/roster')).status_code==403
    r=await s.client.get('/api/v1/staff-options/'+purpose)
    assert r.status_code==200 and r.json()['total']==2
    assert {v['id'] for v in r.json()['items']}=={s.people[0].id,s.people[1].id}
    assert all(set(row)=={'id','employee_no','name'} for row in r.json()['items'])
    s.set_scope('company',permissions=frozenset())
    assert (await s.client.get('/api/v1/staff-options/'+purpose)).status_code==403

@pytest.mark.asyncio
async def test_designer_choices_do_not_require_account_or_hr_admin(sample):
    s=sample;s.set_scope('self',permissions=frozenset({'flow:write'}))
    r=await s.client.get('/api/v1/flow/designer-options')
    assert r.status_code==200 and set(r.json())=={'users','roles','positions'}
    assert (await s.client.get('/api/v1/rbac/users')).status_code==403
    assert (await s.client.get('/api/v1/hr/positions')).status_code==403
    s.set_scope('company',permissions=frozenset({'flow:read'}))
    assert (await s.client.get('/api/v1/flow/designer-options')).status_code==403

@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['foreign_rename','foreign_status','foreign_parent','move_foreign_child','root_create','foreign_create','foreign_position'])
async def test_department_writes_respect_configured_scope_and_leave_records(sample,operation):
    from app.models.system import Department
    s=sample;s.set_scope('dept',permissions=frozenset({'department:create','department:update','employee:write'}))
    own=s.departments[0];other=s.departments[1]
    before={d.id:(d.name,d.parent_id,d.level,d.path,d.status) for d in [own,other,s.child]}
    jobs={
     'foreign_rename':('PATCH',f'/departments/{other.id}',{'name':'不应保存'}),
     'foreign_status':('PATCH',f'/departments/{other.id}',{'status':'disabled'}),
     'foreign_parent':('PATCH',f'/departments/{own.id}',{'name':'不应保存','parent_id':other.id}),
     'move_foreign_child':('PATCH',f'/departments/{own.id}',{'parent_id':s.child.id}),
     'root_create':('POST','/departments',{'code':s.prefix+'-new','name':'不应创建'}),
     'foreign_create':('POST','/departments',{'code':s.prefix+'-new','name':'不应创建','parent_id':other.id}),
     'foreign_position':('POST','/hr/positions',{'code':s.prefix+'-pos','name':'不应创建','department_id':other.id}),
    }
    method,path,body=jobs[operation];r=await s.client.request(method,'/api/v1'+path,json=body);assert r.status_code==404,(operation,r.text)
    for d in [own,other,s.child]:
        await s.db.refresh(d);assert (d.name,d.parent_id,d.level,d.path,d.status)==before[d.id]
    assert (await s.db.execute(select(func.count(Department.id)))).scalar_one()==3

@pytest.mark.asyncio
async def test_allowed_department_create_and_move_update_all_descendants(sample,monkeypatch):
    # 此旧样本只验证部门树；真实登录和等待收权由独立专项核对。
    import app.api.org as org_api
    async def trusted_scope_identity(*args,**kwargs):return None
    monkeypatch.setattr(org_api,'current_login',trusted_scope_identity)
    from app.models.system import Department
    from app.services.org_tree import build_path
    s=sample;s.set_scope('company',permissions=frozenset({'department:create','department:update','department:read'}))
    own,other=s.departments
    own.path=build_path(own.id,None);other.path=build_path(other.id,None);s.child.path=build_path(s.child.id,own.path);await s.db.flush()
    r=await s.client.post('/api/v1/departments',json={'code':s.prefix+'-leaf','name':'合成下级','parent_id':s.child.id});assert r.status_code==201
    leaf_id=r.json()['id']
    r=await s.client.patch(f'/api/v1/departments/{own.id}',json={'parent_id':other.id});assert r.status_code==200,r.text
    await s.db.refresh(own);await s.db.refresh(s.child);leaf=await s.db.get(Department,leaf_id)
    assert own.path==build_path(own.id,other.path) and own.level==2
    assert s.child.path==build_path(s.child.id,own.path) and s.child.level==3
    assert leaf.path==build_path(leaf.id,s.child.path) and leaf.level==4
    # 即使旧路径丢失，真实上下级关系仍阻止循环。
    own.path=None;s.child.path=None;await s.db.flush()
    r=await s.client.patch(f'/api/v1/departments/{other.id}',json={'parent_id':leaf.id});assert r.status_code==404


@pytest.mark.asyncio
@pytest.mark.parametrize('lookup,role_status,user_status,expected', [('code','active','active',True),('id','active','active',True),('code','disabled','active',False),('id','disabled','active',False),('code','active','disabled',False),('id','active','disabled',False)])
async def test_approval_role_selection_uses_configured_active_role(sample,lookup,role_status,user_status,expected):
    from app.services.approval_runtime import resolve_assignees
    s=sample
    role=Role(code='role_'+secrets.token_hex(5),name='合成审批角色',status=role_status,data_scope_type='self')
    user=User(username='role_'+secrets.token_hex(5),password_hash='not-a-credential',status=user_status,must_change_password=False)
    s.db.add_all([role,user]);await s.db.flush();s.db.add(UserRole(role_id=role.id,user_id=user.id));await s.db.flush()
    found=await resolve_assignees(s.db,{'type':'role','role':role.code if lookup=='code' else str(role.id)},s.people[0].id)
    assert found==([user.id] if expected else [])
