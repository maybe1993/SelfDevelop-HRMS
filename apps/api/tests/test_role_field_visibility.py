"""角色显示设置基础；不把本文件通过当作业务接口已全部接入。"""
from types import SimpleNamespace
from copy import deepcopy
import pytest
from sqlalchemy import select
from app.models.system import Role, User
from app.services.permissions import Principal
from app.services.field_visibility import (
    checked_policy, legacy_policy, merge_policies, policies_for_roles, policy_pairs,
    field_mode, display_value, FieldVisibilityError,
)
from tests.test_hs02_sessions import accounts
from tests.rbac_client import patch_role, role_body


@pytest.mark.parametrize('value', [True, [], 'visible', {'unknown': {}},
    {'payroll:view_amount': {'personnel':'visible'}},
    {'payroll:view_amount': {'payroll':'masked'}},
    {'employee:view_identity': {'personnel':True}}])
def test_unknown_or_wrong_visibility_rejected(value):
    with pytest.raises(FieldVisibilityError):checked_policy(value)


def test_default_hidden_mask_and_exact_context_union():
    empty=Principal(user_id=1,username='合成角色',employee_id=None)
    assert field_mode(empty,'payroll:view_amount','payroll')=='hidden'
    personnel=legacy_policy(['employee:read'])
    approval=legacy_policy(['flow:read'])
    combined=merge_policies([personnel,approval])
    user=Principal(user_id=1,username='合成多角色',employee_id=None,field_visibility=policy_pairs(combined))
    assert field_mode(user,'employee:view_identity','personnel')=='masked'
    assert field_mode(user,'employee:view_identity','approval')=='visible'
    assert field_mode(user,'payroll:view_amount','payroll')=='hidden'
    assert field_mode(user,'payroll:view_amount','approval')=='visible'
    assert display_value('310101199001011234','masked',kind='identity')=='310101********1234'
    assert display_value('13812348000','masked',kind='phone')=='138****8000'
    assert display_value('abc@example.test','masked',kind='email')=='a***@example.test'
    assert display_value('0','hidden')=='***'
    assert display_value(None,'hidden') is None
    assert display_value({'nested':'原资料'},'hidden')=='***'
    assert combined['employee:view_identity']['personnel']=='masked'
    assert personnel['employee:view_identity']['personnel']=='masked'


def test_disabled_role_does_not_restore_sensitive_fields():
    rows=[SimpleNamespace(status='disabled',field_visibility=legacy_policy(['payroll:read'])),
          SimpleNamespace(status='active',field_visibility={})]
    assert policies_for_roles(rows)=={}
    superuser=Principal(user_id=1,username='合成超管',employee_id=None,is_super=True)
    assert field_mode(superuser,'employee:view_identity','personnel')=='masked'
    assert field_mode(superuser,'payroll:view_amount','payroll')=='visible'


def test_legacy_employee_todo_keeps_assigned_form_visibility_without_payroll_page():
    policy=legacy_policy(['portal:access'])
    assert policy['payroll:view_amount']=={'approval':'visible'}
    assert policy['employee:view_identity']=={'approval':'visible'}
    principal=Principal(user_id=1,username='原员工待办角色',employee_id=1,
                        permission_codes=frozenset({'portal:access'}),field_visibility=policy_pairs(policy))
    assert field_mode(principal,'payroll:view_amount','payroll')=='hidden'
    assert field_mode(principal,'employee:view_identity','personnel')=='hidden'
    assert not principal.has_permission('payroll:read')


@pytest.mark.asyncio
async def test_role_policy_saved_reloaded_revoke_and_no_function_expansion(accounts):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    worker,r=await s.login();assert r.status_code==200
    assert (await worker.get('/api/v1/auth/me')).json()['field_visibility']=={}
    expected={'payroll:view_amount':{'payroll':'visible','approval':'hidden'},
              'employee:view_identity':{'personnel':'masked'}}
    r=await patch_role(admin, s.rid, {'field_visibility':expected,'expected_field_visibility':{}})
    assert r.status_code==200
    assert (await worker.get('/api/v1/auth/me')).status_code==401
    worker,r=await s.login();assert r.status_code==200
    me=(await worker.get('/api/v1/auth/me')).json()
    assert me['field_visibility']==expected and me['permissions']==['employee:read']
    assert (await worker.get('/api/v1/payroll/tasks')).status_code==403
    roles=(await admin.get('/api/v1/rbac/roles')).json()
    assert next(row for row in roles if row['id']==s.rid)['field_visibility']==expected
    r=await patch_role(admin, s.rid, {'name':'合成角色仅改名称'})
    assert r.status_code==200
    async with s.factory() as db:assert (await db.get(Role,s.rid)).field_visibility==expected
    r=await patch_role(admin, s.rid, {'field_visibility':{'unknown':{}}})
    assert r.status_code==404
    async with s.factory() as db:assert (await db.get(Role,s.rid)).field_visibility==expected
    worker,r=await s.login();assert r.status_code==200
    r=await patch_role(admin, s.rid, {'field_visibility':{},'expected_field_visibility':expected})
    assert r.status_code==200 and (await worker.get('/api/v1/auth/me')).status_code==401
    worker,r=await s.login();assert r.status_code==200
    assert (await worker.get('/api/v1/auth/me')).json()['field_visibility']=={}


@pytest.mark.asyncio
async def test_new_role_defaults_hidden_and_catalog_requires_role_management(accounts):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    worker,r=await s.login();assert r.status_code==200
    catalog=await admin.get('/api/v1/rbac/field-visibility-catalog')
    assert catalog.status_code==200
    assert any(row['code']=='payroll:view_amount' for row in catalog.json())
    assert (await worker.get('/api/v1/rbac/field-visibility-catalog')).status_code==403
    # 通过正常新增角色入口验证默认值，清理时仍只处理独立库。
    from uuid import uuid4
    code='fv_'+uuid4().hex[:12]
    r=await admin.post('/api/v1/rbac/roles',json={'code':code,'name':'新建默认隐藏角色',
        'permission_codes':['payroll:read'],'data_scope_type':'self'})
    assert r.status_code==201
    role_id=r.json()['id']
    try:
        roles=(await admin.get('/api/v1/rbac/roles')).json()
        assert next(row for row in roles if row['id']==role_id)['field_visibility']=={}
    finally:
        from sqlalchemy import delete
        from app.models.system import RolePermission
        async with s.factory() as db:
            await db.execute(delete(RolePermission).where(RolePermission.role_id==role_id))
            await db.execute(delete(Role).where(Role.id==role_id));await db.commit()


@pytest.mark.asyncio
async def test_corrupt_stored_display_policy_does_not_open_login(accounts):
    s=accounts
    async with s.factory() as db:
        role=await db.get(Role,s.rid)
        role.field_visibility={'payroll:view_amount':{'payroll':'unexpected'}}
        await db.commit()
    _,r=await s.login()
    assert r.status_code==403 and r.json()['code']=='FIELD_VISIBILITY_INVALID'


@pytest.mark.asyncio
async def test_display_update_requires_original_policy_and_rejects_stale_form_without_other_changes(accounts):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    first={'payroll:view_amount':{'payroll':'visible'}}
    incomplete = await role_body(admin, s.rid, {'field_visibility': first})
    del incomplete['expected_field_visibility']
    missing = await admin.patch(f'/api/v1/rbac/roles/{s.rid}', json=incomplete)
    assert missing.status_code == 409 and missing.json()['code'] == 'ROLE_DISPLAY_CHANGED'
    saved=await patch_role(admin, s.rid, {'field_visibility':first,'expected_field_visibility':{}})
    assert saved.status_code==200
    async with s.factory() as db:
        before=deepcopy((await db.get(Role,s.rid)).field_visibility)
        version=(await db.get(User,s.uid)).session_version
    stale=await patch_role(admin, s.rid, {
        'field_visibility':{},'expected_field_visibility':{},'name':'过期表单不能改名','permission_codes':[]})
    assert stale.status_code==409 and stale.json()['code']=='ROLE_DISPLAY_CHANGED'
    async with s.factory() as db:
        role=await db.get(Role,s.rid)
        assert role.field_visibility==before and role.name=='隔离测试'
        assert (await db.get(User,s.uid)).session_version==version
    roles=(await admin.get('/api/v1/rbac/roles')).json()
    assert next(row for row in roles if row['id']==s.rid)['permission_codes']==['employee:read']


@pytest.mark.asyncio
async def test_two_display_updates_wait_for_same_role_and_only_one_can_save(accounts):
    import asyncio
    from sqlalchemy import text
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    policies=[{'payroll:view_amount':{'payroll':'visible'}},{'insurance:view_base':{'insurance':'visible'}}]
    token=(await role_body(admin,s.rid,{}))['expected_configuration_token']
    async with s.factory() as holder:
        await holder.execute(select(Role).where(Role.id==s.rid).with_for_update())
        jobs=[asyncio.create_task(admin.patch(f'/api/v1/rbac/roles/{s.rid}',json={
            'field_visibility':policy,'expected_field_visibility':{},'expected_configuration_token':token})) for policy in policies]
        async with s.factory() as observer:
            waiting=0
            for _ in range(200):
                await observer.execute(text('SELECT pg_stat_clear_snapshot()'))
                waiting=await observer.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND (query LIKE '%FROM role%' OR wait_event='advisory')"))
                if waiting>=2:break
                await asyncio.sleep(.05)
        await holder.rollback()
        responses=await asyncio.gather(*jobs)
    assert waiting>=2,'必须观察到两份保存请求均等待实际数据库锁，才算并发证据'
    assert sorted(response.status_code for response in responses)==[200,409]
    winner=next(policies[i] for i,response in enumerate(responses) if response.status_code==200)
    async with s.factory() as db:assert (await db.get(Role,s.rid)).field_visibility==winner
