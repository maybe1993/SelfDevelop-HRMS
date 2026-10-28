"""登录安全：真实隔离PostgreSQL和Redis，含独立连接并发。"""
import asyncio
import secrets
from types import SimpleNamespace
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from app.main import app
from app.api.deps import get_current_principal
from app.core import cache
from app.core.config import get_settings
from app.core.db import get_session
from app.core.security import hash_password
from app.models.system import User, Role, UserRole, Permission, RolePermission

@pytest_asyncio.fixture
async def accounts(monkeypatch):
    from redis.asyncio import Redis
    from sqlalchemy.engine import make_url
    settings=get_settings();assert make_url(settings.DATABASE_URL).database.startswith(('isolated','hs02_'))
    engine=create_async_engine(settings.DATABASE_URL,poolclass=NullPool)
    factory=async_sessionmaker(engine,expire_on_commit=False)
    redis=Redis.from_url(settings.REDIS_URL,decode_responses=True);monkeypatch.setattr(cache,'_client',redis)
    prefix='hs02_'+secrets.token_hex(6);password=secrets.token_hex(12)
    async with factory() as db:
        role=Role(code=prefix,name='隔离测试',data_scope_type='company',status='active')
        adminrole=Role(code=prefix+'_admin',name='隔离管理员',is_super=True,status='active')
        db.add_all([role,adminrole]);await db.flush()
        perm=(await db.execute(select(Permission).where(Permission.code=='employee:read'))).scalar_one_or_none()
        if perm is None:perm=Permission(code='employee:read',name='查看员工',module='employee');db.add(perm);await db.flush()
        db.add(RolePermission(role_id=role.id,permission_id=perm.id))
        user=User(username=prefix,password_hash=hash_password(password),status='active',must_change_password=False)
        admin=User(username=prefix+'_admin',password_hash=hash_password(password),status='active',must_change_password=False)
        db.add_all([user,admin]);await db.flush()
        db.add_all([UserRole(user_id=user.id,role_id=role.id),UserRole(user_id=admin.id,role_id=adminrole.id)])
        await db.commit();uid,aid,rid,arid=user.id,admin.id,role.id,adminrole.id
    old=dict(app.dependency_overrides);app.dependency_overrides.pop(get_current_principal,None)
    async def session():
        async with factory() as db:
            try:yield db;await db.commit()
            except Exception:await db.rollback();raise
    app.dependency_overrides[get_session]=session
    clients=[]
    def client():
        c=AsyncClient(transport=ASGITransport(app=app),base_url='https://session.test',headers={'Origin':'https://session.test'})
        clients.append(c);return c
    async def login(c=None,pw=password,is_admin=False):
        c=c or client()
        r=await c.post('/api/v1/auth/login',json={'username':prefix+('_admin' if is_admin else ''),'password':pw})
        if r.status_code==200:c.headers['X-CSRF-Token']=c.cookies.get('csrf_token')
        return c,r
    try:yield SimpleNamespace(uid=uid,aid=aid,rid=rid,password=password,new=secrets.token_hex(12),client=client,login=login,factory=factory,redis=redis)
    finally:
        from app.core.session import invalidate_sessions_for_users
        # monkeypatch清理故障由具体用例恢复，避免污染后续用例。
        async with factory() as db:
            await db.execute(delete(UserRole).where(UserRole.user_id.in_([uid,aid])))
            await db.execute(delete(RolePermission).where(RolePermission.role_id.in_([rid,arid])))
            await db.execute(delete(User).where(User.id.in_([uid,aid])))
            await db.execute(delete(Role).where(Role.id.in_([rid,arid])));await db.commit()
        await invalidate_sessions_for_users(redis,[uid,aid])
        for c in clients:await c.aclose()
        app.dependency_overrides.clear();app.dependency_overrides.update(old)
        await redis.aclose();await engine.dispose()

@pytest.mark.asyncio
async def test_password_change_revokes_both_logins(accounts):
    s=accounts;a,ra=await s.login();b,rb=await s.login();assert ra.status_code==rb.status_code==200
    r=await a.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new});assert r.status_code==200
    for c in [a,b]:assert (await c.get('/api/v1/auth/me')).status_code==401
    assert (await s.login(pw=s.password))[1].status_code==401
    assert (await s.login(pw=s.new))[1].status_code==200

@pytest.mark.asyncio
async def test_forced_password_cannot_bypass_business_api(accounts):
    s=accounts
    async with s.factory() as db:
        u=await db.get(User,s.uid);u.must_change_password=True;await db.commit()
    c,r=await s.login();assert r.status_code==200
    me=await c.get('/api/v1/auth/me');assert me.status_code==200 and me.json()['must_change_password'] is True
    for method,path,body in [('GET','/api/v1/employees',None),('POST','/api/v1/payroll/calculate',{'period':'2026-10','scheme_id':1})]:
        denied=await c.request(method,path,json=body)
        assert denied.status_code==403 and denied.json()['code']=='PASSWORD_CHANGE_REQUIRED'
    assert (await c.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new})).status_code==200
    c,r=await s.login(pw=s.new);assert r.status_code==200
    assert (await c.get('/api/v1/employees')).status_code==200

@pytest.mark.asyncio
async def test_existing_login_respects_forced_flag_and_disabled_user(accounts):
    s=accounts;c,r=await s.login();assert r.status_code==200
    async with s.factory() as db:
        u=await db.get(User,s.uid);u.must_change_password=True;await db.commit()
    assert (await c.get('/api/v1/employees')).status_code==403
    async with s.factory() as db:
        u=await db.get(User,s.uid);u.status='disabled';await db.commit()
    assert (await c.get('/api/v1/auth/me')).status_code==401
    assert (await c.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new})).status_code==401

@pytest.mark.asyncio
@pytest.mark.parametrize('action',['self_change','admin_reset','disable','role_scope','role_permissions','user_roles'])
async def test_redis_cleanup_failure_cannot_restore_old_sessions(accounts,monkeypatch,action):
    from redis.exceptions import ConnectionError
    s=accounts;a,ra=await s.login();b,rb=await s.login();admin,rr=await s.login(is_admin=True)
    olda=a.cookies.get('session_id');oldb=b.cookies.get('session_id')
    async def broken_delete(*args,**kwargs):raise ConnectionError('isolated injected cleanup failure')
    with monkeypatch.context() as m:
        m.setattr(s.redis,'delete',broken_delete)
        if action=='self_change':r=await a.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new})
        elif action=='admin_reset':r=await admin.patch(f'/api/v1/rbac/users/{s.uid}',json={'reset_password':s.new})
        elif action=='disable':r=await admin.patch(f'/api/v1/rbac/users/{s.uid}',json={'status':'disabled'})
        elif action=='role_scope':r=await admin.patch(f'/api/v1/rbac/roles/{s.rid}',json={'data_scope_type':'self'})
        elif action=='role_permissions':r=await admin.post(f'/api/v1/rbac/roles/{s.rid}/permissions',json={'permission_codes':[]})
        else:r=await admin.patch(f'/api/v1/rbac/users/{s.uid}',json={'role_ids':[]})
        assert r.status_code==200,r.text
    # Redis原件仍在，恢复连接后也不能恢复旧权限。
    assert await s.redis.exists('session:'+oldb)
    for c in [a,b]:assert (await c.get('/api/v1/employees')).status_code==401

@pytest.mark.asyncio
async def test_concurrent_password_changes_only_one_wins(accounts):
    s=accounts;a,_=await s.login();b,_=await s.login()
    from sqlalchemy import text
    async with s.factory() as holder:
        await holder.execute(select(User).where(User.id==s.uid).with_for_update())
        jobs=[asyncio.create_task(c.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.new+str(i)})) for i,c in enumerate([a,b])]
        async with s.factory() as observer:
            for _ in range(100):
                await observer.execute(text("SELECT pg_stat_clear_snapshot()"))
                waiting=(await observer.execute(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE '%app_user%'"))).scalar_one()
                if waiting>=2:break
                await asyncio.sleep(.05)
            both_waiting=waiting>=2
        await holder.rollback()
        responses=await asyncio.gather(*jobs)
    assert both_waiting, '两次请求必须同时等待账号锁，才算并发证据'
    assert sorted(r.status_code for r in responses)==[200,401]

@pytest.mark.asyncio
async def test_wrong_password_preserves_logins_and_database(accounts):
    s=accounts;a,_=await s.login();b,_=await s.login()
    r=await a.post('/api/v1/auth/change-password',json={'old_password':'wrong-isolated','new_password':s.new});assert r.status_code==400
    assert (await a.get('/api/v1/employees')).status_code==200
    assert (await b.get('/api/v1/employees')).status_code==200
    assert (await s.login(pw=s.password))[1].status_code==200

@pytest.mark.asyncio
async def test_redis_read_failure_denies_access_and_partial_login_sets_no_cookie(accounts,monkeypatch):
    from redis.exceptions import ConnectionError
    s=accounts;c,_=await s.login()
    async def broken(*args,**kwargs):raise ConnectionError('isolated outage')
    with monkeypatch.context() as m:
        m.setattr(s.redis,'get',broken)
        assert (await c.get('/api/v1/employees')).status_code==503
    original=s.redis.set
    async def fail_csrf(key,*args,**kwargs):
        if str(key).startswith('csrf:'):raise ConnectionError('isolated partial store')
        return await original(key,*args,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(s.redis,'set',fail_csrf)
        other,r=await s.login()
        assert r.status_code==503 and 'set-cookie' not in r.headers
        assert (await other.get('/api/v1/employees')).status_code==401

@pytest.mark.asyncio
async def test_login_overlapping_admin_reset_cannot_keep_old_session(accounts,monkeypatch):
    s=accounts;admin,r=await s.login(is_admin=True);assert r.status_code==200
    reached=asyncio.Event();release=asyncio.Event();original=s.redis.set
    async def paused_store(key,*args,**kwargs):
        if str(key).startswith('session:'):
            reached.set();await asyncio.wait_for(release.wait(),5)
        return await original(key,*args,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(s.redis,'set',paused_store)
        login_job=asyncio.create_task(s.login())
        await asyncio.wait_for(reached.wait(),5)
        reset_job=asyncio.create_task(admin.patch(f'/api/v1/rbac/users/{s.uid}',json={'reset_password':s.new}))
        await asyncio.sleep(.1)
        release.set()
        (c,login),reset=await asyncio.gather(login_job,reset_job)
    assert login.status_code==reset.status_code==200
    assert (await c.get('/api/v1/employees')).status_code==401
    assert (await s.login(pw=s.password))[1].status_code==401
    new,r=await s.login(pw=s.new);assert r.status_code==200
    assert (await new.get('/api/v1/employees')).json()['code']=='PASSWORD_CHANGE_REQUIRED'


@pytest.mark.asyncio
async def test_unchanged_password_is_a_correctable_form_error(accounts):
    s=accounts;c,_=await s.login()
    r=await c.post('/api/v1/auth/change-password',json={'old_password':s.password,'new_password':s.password})
    assert r.status_code==400 and r.json()['code']=='PASSWORD_UNCHANGED'
    assert (await c.get('/api/v1/employees')).status_code==200
