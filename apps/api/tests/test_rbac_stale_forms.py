"""角色功能/范围、账号关联的旧表单必须拒绝整次写入。"""
import pytest
from tests.test_hs02_sessions import accounts


@pytest.mark.asyncio
async def test_old_role_function_and_scope_form_cannot_replace_new_settings(accounts):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    roles=(await admin.get('/api/v1/rbac/roles')).json()
    original=next(row for row in roles if row['id']==s.rid)
    token=original.get('configuration_token','legacy')
    saved=await admin.patch(f'/api/v1/rbac/roles/{s.rid}',json={
        'permission_codes':['insurance:read'],'data_scope_type':'company','expected_configuration_token':token})
    assert saved.status_code==200
    stale=await admin.patch(f'/api/v1/rbac/roles/{s.rid}',json={
        'permission_codes':original['permission_codes'],'data_scope_type':'self','expected_configuration_token':token})
    assert stale.status_code==409
    final=next(row for row in (await admin.get('/api/v1/rbac/roles')).json() if row['id']==s.rid)
    assert final['permission_codes']==['insurance:read'] and final['data_scope_type']=='company'


@pytest.mark.asyncio
async def test_old_user_form_cannot_replace_new_account_settings(accounts):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    users=(await admin.get('/api/v1/rbac/users?page_size=200')).json()['items']
    original=next(row for row in users if row['id']==s.uid)
    token=original.get('configuration_token','legacy')
    saved=await admin.patch(f'/api/v1/rbac/users/{s.uid}',json={
        'display_name':'另一经办已保存','expected_configuration_token':token})
    assert saved.status_code==200
    stale=await admin.patch(f'/api/v1/rbac/users/{s.uid}',json={
        'display_name':'旧表单不能覆盖','role_ids':[],'expected_configuration_token':token})
    assert stale.status_code==409
    final=next(row for row in (await admin.get('/api/v1/rbac/users?page_size=200')).json()['items'] if row['id']==s.uid)
    assert final['display_name']=='另一经办已保存' and [r['id'] for r in final['roles']]==[s.rid]


@pytest.mark.asyncio
async def test_missing_original_configuration_rejects_role_grant_and_user_without_changes(accounts):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    before_roles=(await admin.get('/api/v1/rbac/roles')).json()
    before_users=(await admin.get('/api/v1/rbac/users?page_size=200')).json()
    for response in [
        await admin.patch(f'/api/v1/rbac/roles/{s.rid}',json={'name':'不能保存'}),
        await admin.post(f'/api/v1/rbac/roles/{s.rid}/permissions',json={'permission_codes':[]}),
        await admin.patch(f'/api/v1/rbac/users/{s.uid}',json={'status':'disabled'})]:
        assert response.status_code==409
    assert (await admin.get('/api/v1/rbac/roles')).json()==before_roles
    assert (await admin.get('/api/v1/rbac/users?page_size=200')).json()==before_users


@pytest.mark.asyncio
async def test_old_selected_roles_block_new_account_and_batch_without_partial_users(accounts):
    from uuid import uuid4
    from sqlalchemy import delete,select
    from app.models.system import Employee
    from tests.rbac_client import patch_role, post_account
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    roles=(await admin.get('/api/v1/rbac/roles')).json()
    old=next(row for row in roles if row['id']==s.rid)['configuration_token']
    async with s.factory() as db:
        employee=Employee(employee_no='ST'+uuid4().hex[:12],name='合成待建账号员工',status='active')
        db.add(employee);await db.commit();eid=employee.id
    try:
        assert (await patch_role(admin,s.rid,{'permission_codes':['insurance:read']})).status_code==200
        before=(await admin.get('/api/v1/rbac/users?page_size=200')).json()
        for path,body in [('/api/v1/rbac/users',{'username':'stale_'+uuid4().hex[:12],'employee_id':eid}),
                          ('/api/v1/rbac/users/match-employees',{})]:
            response=await admin.post(path,json={**body,'password':s.new,'role_ids':[s.rid],'expected_role_tokens':{s.rid:old}})
            assert response.status_code==409 and response.json()['code']=='ASSIGNED_ROLES_CHANGED'
        assert (await admin.get('/api/v1/rbac/users?page_size=200')).json()==before
        # 同一员工、同一最新角色，重新核对后可正常建号。
        response=await post_account(admin,'/api/v1/rbac/users',{'username':'fresh_'+uuid4().hex[:12],
            'employee_id':eid,'password':s.new,'role_ids':[s.rid]})
        assert response.status_code==201
    finally:
        from app.models.system import User,UserRole
        async with s.factory() as db:
            ids=select(User.id).where(User.employee_id==eid)
            await db.execute(delete(UserRole).where(UserRole.user_id.in_(ids)))
            await db.execute(delete(User).where(User.employee_id==eid))
            await db.execute(delete(Employee).where(Employee.id==eid));await db.commit()
