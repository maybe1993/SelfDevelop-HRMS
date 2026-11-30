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
