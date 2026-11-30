"""角色修改和账号重新分配角色的真实独立事务交错检查。"""
import asyncio
import pytest
from sqlalchemy import select, text
from app.api import rbac
from app.models.system import Role, UserRole
from tests.test_hs02_sessions import accounts
from tests.rbac_client import role_body, user_body, patch_user, grant_role


@pytest.mark.asyncio
async def test_role_update_and_same_user_assignment_do_not_deadlock_or_keep_old_login(accounts, monkeypatch):
    s=accounts;admin,response=await s.login(is_admin=True);assert response.status_code==200
    old,response=await s.login();assert response.status_code==200
    entered=asyncio.Event();release=asyncio.Event();original=rbac.bump_session_versions
    async def paused(db,ids):
        if s.uid in ids and not entered.is_set():
            entered.set();await asyncio.wait_for(release.wait(),30)
        await original(db,ids)
    monkeypatch.setattr(rbac,'bump_session_versions',paused)
    role_change=await role_body(admin,s.rid,{'data_scope_type':'self'})
    user_change=await user_body(admin,s.uid,{'role_ids':[s.rid]})
    changing=asyncio.create_task(admin.patch(f'/api/v1/rbac/roles/{s.rid}',json=role_change))
    assigning=None;waiting=0
    try:
        await asyncio.wait_for(entered.wait(),30)
        assigning=asyncio.create_task(admin.patch(f'/api/v1/rbac/users/{s.uid}',json=user_change))
        async with s.factory() as observer:
            for _ in range(200):
                await observer.execute(text('SELECT pg_stat_clear_snapshot()'))
                waiting=await observer.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND (query LIKE '%user_role%' OR wait_event='advisory')"))
                if waiting:break
                await asyncio.sleep(.05)
    finally:
        release.set()
        jobs=[changing]+([assigning] if assigning else [])
        results=await asyncio.wait_for(asyncio.gather(*jobs,return_exceptions=True),30)
    assert waiting,'必须观察到实际数据库等待，才算交错证据'
    assert len(results)==2 and sorted(getattr(result,'status_code',0) for result in results)==[200,409], [type(result).__name__ if isinstance(result,Exception) else result.status_code for result in results]
    assert (await patch_user(admin,s.uid,{'role_ids':[s.rid]})).status_code==200
    assert (await old.get('/api/v1/auth/me')).status_code==401
    current,response=await s.login();assert response.status_code==200
    async with s.factory() as db:
        assert (await db.get(Role,s.rid)).data_scope_type=='self'
        assert list(await db.scalars(select(UserRole.role_id).where(UserRole.user_id==s.uid)))==[s.rid]


@pytest.mark.asyncio
async def test_waiting_role_write_rechecks_login_after_password_change(accounts):
    s=accounts;admin,response=await s.login(is_admin=True);assert response.status_code==200
    assert (await grant_role(admin,s.rid,{'permission_codes':['system:rbac']})).status_code==200
    worker,response=await s.login();assert response.status_code==200
    role_change=await role_body(worker,s.rid,{'name':'已失效的旧表单不得保存'})
    changing=None;waiting=0
    async with s.factory() as holder:
        await holder.execute(text('SELECT pg_advisory_xact_lock(1796040601)'))
        changing=asyncio.create_task(worker.patch(f'/api/v1/rbac/roles/{s.rid}',json=role_change))
        try:
            async with s.factory() as observer:
                for _ in range(200):
                    await observer.execute(text('SELECT pg_stat_clear_snapshot()'))
                    waiting=await observer.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND wait_event='advisory'"))
                    if waiting:break
                    await asyncio.sleep(.05)
            assert waiting,'必须观察到旧表单实际等待'
            changed=await worker.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new})
            assert changed.status_code==200
        finally:
            await holder.rollback()
            response=await asyncio.wait_for(changing,30)
    assert response.status_code==401
    async with s.factory() as db:assert (await db.get(Role,s.rid)).name=='隔离测试'
    current,response=await s.login(pw=s.new);assert response.status_code==200
