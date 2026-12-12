"""在服务器隔离库中用真实登录检查公司密码要求及保存顺序。"""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.core.session import invalidate_sessions_for_users
from app.models.password_policy import PasswordPolicy
from app.models.system import Department, Employee, User, UserRole
from app.services.password_policy import lock_policy
from tests.rbac_client import grant_role, patch_user, user_body
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import wait_for_holder

ADMIN_RULE = '/api/v1/rbac/password-policy'
USER_RULE = '/api/v1/auth/password-policy'
USERS = '/api/v1/rbac/users'
CHANGE = '/api/v1/auth/change-password'
DEFAULT = dict(enabled=False, min_length=8, min_types=2, version=0)
RULE = dict(enabled=True, min_length=14, min_types=4, expected_version=0)
FEW_TYPES = 'syntheticlowercase'
GOOD = 'Synthet1c!Fixture'


@pytest_asyncio.fixture
async def company(accounts):
    s = accounts
    s.admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    async with s.factory() as db:
        assert await db.get(PasswordPolicy, 1) is None
        original_ids = set(await db.scalars(select(User.id)))
        dept = Department(code=uuid4().hex[:16], name='隔离密码测试', status='active', level=1)
        db.add(dept)
        await db.flush()
        employee = Employee(employee_no='POL-' + uuid4().hex[:12], name='合成员工',
                            department_id=dept.id, status='active', hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
        db.add(employee)
        await db.commit()
        s.employee_id, s.employee_no, dept_id = employee.id, employee.employee_no, dept.id
    try:
        yield s
    finally:
        async with s.factory() as db:
            new_ids = set(await db.scalars(select(User.id))) - original_ids
            await db.execute(delete(UserRole).where(UserRole.user_id.in_(new_ids)))
            await db.execute(delete(User).where(User.id.in_(new_ids)))
            await db.execute(delete(Employee).where(Employee.id == s.employee_id))
            await db.execute(delete(Department).where(Department.id == dept_id))
            await db.execute(delete(PasswordPolicy))
            await db.commit()
        await invalidate_sessions_for_users(s.redis, new_ids)


async def enable(admin):
    response = await admin.put(ADMIN_RULE, json=RULE)
    assert response.status_code == 200
    assert response.json() == dict(enabled=True, min_length=14, min_types=4, version=1)
    return response.json()


async def login_new(s, username, password):
    client = s.client()
    response = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    if response.status_code == 200:
        client.headers['X-CSRF-Token'] = client.cookies.get('csrf_token')
    return client, response


async def account_snapshot(s):
    async with s.factory() as db:
        return list((await db.execute(select(
            User.id, User.password_hash, User.must_change_password, User.session_version,
        ).order_by(User.id))).all())


@pytest.mark.asyncio
async def test_rule_requires_account_management_and_old_login_still_works(company):
    s = company
    staff, response = await s.login()
    assert response.status_code == 200
    assert (await s.client().get(USER_RULE)).status_code == 401
    assert (await staff.get(USER_RULE)).json() == DEFAULT
    assert (await staff.get(ADMIN_RULE)).status_code == 403
    assert (await staff.put(ADMIN_RULE, json=RULE)).status_code == 403
    assert (await s.admin.get(ADMIN_RULE)).json() == DEFAULT

    saved = await enable(s.admin)
    later_admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    assert (await later_admin.get(ADMIN_RULE)).json() == saved
    async with s.factory() as db:
        row = await db.get(PasswordPolicy, 1)
        assert (row.enabled, row.min_length, row.min_types, row.version) == (True, 14, 4, 1)
    assert (await staff.get('/api/v1/auth/me')).status_code == 200
    old, response = await s.login()
    assert response.status_code == 200 and response.json()['must_change_password'] is False
    assert (await old.get(USER_RULE)).json() == saved
    print('PASSWORD_RULE_ACCESS admin_save=200 admin_readback=200 staff_save=403 old_login=200 database=verified')


@pytest.mark.asyncio
async def test_rule_reads_for_account_manager_read_only_and_first_login_employee(company):
    s = company
    saved = await enable(s.admin)
    username = 'pol-read-' + uuid4().hex[:12]
    created = await s.admin.post(USERS, json={
        'username': username, 'password': GOOD, 'employee_id': s.employee_id,
    })
    assert created.status_code == 201
    employee_user_id = created.json()['id']

    async def stored_rule():
        async with s.factory() as db:
            return (await db.execute(select(PasswordPolicy.__table__))).mappings().one()

    before = await stored_rule()
    assert {key: before[key] for key in saved} == saved

    assert (await grant_role(s.admin, s.rid, {'permission_codes': ['system:rbac']})).status_code == 200
    manager, response = await s.login()
    assert response.status_code == 200 and manager.cookies.get('session_id')
    identity = await manager.get('/api/v1/auth/me')
    assert identity.status_code == 200
    me = identity.json()
    assert me['user_id'] == s.uid and not me['is_super']
    assert set(me['permissions']) == {'system:rbac'}
    response = await manager.get(ADMIN_RULE)
    assert response.status_code == 200 and response.json() == saved

    assert (await grant_role(s.admin, s.rid, {'permission_codes': ['employee:read']})).status_code == 200
    reader, response = await s.login()
    assert response.status_code == 200 and reader.cookies.get('session_id')
    identity = await reader.get('/api/v1/auth/me')
    assert identity.status_code == 200
    me = identity.json()
    assert me['user_id'] == s.uid and not me['is_super']
    assert set(me['permissions']) == {'employee:read'}
    denied = await reader.get(ADMIN_RULE)
    assert denied.status_code == 403 and denied.json()['permission'] == 'system:rbac'
    response = await reader.get(USER_RULE)
    assert response.status_code == 200 and response.json() == saved

    employee, response = await login_new(s, username, GOOD)
    assert response.status_code == 200 and employee.cookies.get('session_id')
    identity = await employee.get('/api/v1/auth/me')
    assert identity.status_code == 200
    me = identity.json()
    assert me['user_id'] == employee_user_id and me['employee_id'] == s.employee_id
    assert me['must_change_password'] is True and not me['is_super']
    response = await employee.get(USER_RULE)
    assert response.status_code == 200 and response.json() == saved

    independent, response = await s.login(is_admin=True)
    assert response.status_code == 200
    readback = await independent.get(ADMIN_RULE)
    assert readback.status_code == 200 and readback.json() == saved
    assert await stored_rule() == before


@pytest.mark.asyncio
@pytest.mark.parametrize('patch', [
    {'min_length': 7}, {'min_length': 65}, {'min_length': 8.5},
    {'min_types': 0}, {'min_types': 5}, {'enabled': 'true'},
    {'expected_version': True},
])
async def test_rule_fields_are_bounded_integers_and_explicit_switch(company, patch):
    s = company
    assert (await s.admin.put(ADMIN_RULE, json=RULE | patch)).status_code == 422
    assert (await s.admin.get(ADMIN_RULE)).json() == DEFAULT


@pytest.mark.asyncio
async def test_every_password_write_uses_saved_rule_and_preserves_rejected_records(company):
    s = company
    staff, response = await s.login()
    assert response.status_code == 200
    saved = await enable(s.admin)
    username = 'pol_' + uuid4().hex[:12]
    reset = await user_body(s.admin, s.uid, {'reset_password': FEW_TYPES})
    before = await account_snapshot(s)

    for password in ['Aa1!12345', FEW_TYPES, 'Ab1！' + '证' * 24]:
        requests = (
            (s.admin, 'POST', USERS, {'username': username, 'password': password}),
            (s.admin, 'PATCH', f'{USERS}/{s.uid}', reset | {'reset_password': password}),
            (s.admin, 'POST', USERS + '/match-employees', {'password': password}),
            (staff, 'POST', CHANGE, {'old_password': s.password, 'new_password': password}),
        )
        for client, method, path, body in requests:
            denied = await client.request(method, path, json=body)
            assert denied.status_code == 422
            expected_code = 'PASSWORD_TOO_LONG' if len(password.encode('utf-8')) > 72 else 'PASSWORD_COMPANY_RULE'
            assert denied.json()['code'] == expected_code
    after = await account_snapshot(s)
    assert after == before
    assert (await staff.get('/api/v1/auth/me')).status_code == 200

    created = await s.admin.post(USERS, json={'username': username, 'password': GOOD})
    assert created.status_code == 201
    new, response = await login_new(s, username, GOOD)
    assert response.status_code == 200 and response.json()['must_change_password']
    assert (await new.get(USER_RULE)).json() == saved

    batch = await s.admin.post(USERS + '/match-employees', json={'password': GOOD})
    assert batch.status_code == 200
    assert any(item['username'] == s.employee_no for item in batch.json()['items'])
    _, response = await login_new(s, s.employee_no, GOOD)
    assert response.status_code == 200 and response.json()['must_change_password']

    reset = await patch_user(s.admin, s.uid, {'reset_password': GOOD})
    assert reset.status_code == 200
    assert (await staff.get('/api/v1/auth/me')).status_code == 401
    reset_staff, response = await s.login(pw=GOOD)
    assert response.status_code == 200 and response.json()['must_change_password']
    assert (await reset_staff.get(USER_RULE)).json() == saved
    # 全角标点是一种符号，空格不计作符号。
    invalid = await reset_staff.post(CHANGE, json={'old_password': GOOD, 'new_password': 'Isolated Pass1'})
    assert invalid.status_code == 422 and invalid.json()['code'] == 'PASSWORD_COMPANY_RULE'
    replacement = 'Isolated Pass1！'
    changed = await reset_staff.post(CHANGE, json={'old_password': GOOD, 'new_password': replacement})
    assert changed.status_code == 200
    _, response = await s.login(pw=replacement)
    assert response.status_code == 200 and not response.json()['must_change_password']
    print('PASSWORD_RULE_WRITE blocked_create_reset_batch_change=422 unchanged_account_rows=true accepted_create=201 accepted_reset_batch_change=200 new_logins=verified')


@pytest.mark.asyncio
async def test_disabled_rule_keeps_existing_minima_and_manager_can_enable(company):
    s = company
    assert (await grant_role(s.admin, s.rid, {'permission_codes': ['system:rbac']})).status_code == 200
    manager, response = await s.login()
    assert response.status_code == 200
    assert await enable(manager)
    disabled = RULE | dict(enabled=False, expected_version=1)
    assert (await manager.put(ADMIN_RULE, json=disabled)).json() == dict(
        enabled=False, min_length=14, min_types=4, version=2)
    assert (await s.admin.get(ADMIN_RULE)).json()['enabled'] is False
    username = 'pol_' + uuid4().hex[:12]
    assert (await s.admin.post(USERS, json={'username': username, 'password': 'abcdef'})).status_code == 201
    changed = await manager.post(CHANGE, json={'old_password': s.password, 'new_password': 'abcdefgh'})
    assert changed.status_code == 200


async def wait_for_advisory_requests(s, holder_pid, pending, *, advisory_waits):
    # 第一条保存等待密码规则锁，第二条保存会先等前一条持有的角色管理锁。
    # 从本用例的持锁连接追查，排除其他连接的等待，也无需读取事务内缓存的活动快照。
    query = text('''
        WITH RECURSIVE lock_chain(pid, locktype) AS (
            SELECT CAST(:holder AS integer), CAST(NULL AS text)
            UNION
            SELECT waiter.pid, waiter.locktype
            FROM pg_locks waiter
            JOIN lock_chain blocker ON blocker.pid = ANY(pg_blocking_pids(waiter.pid))
            WHERE NOT waiter.granted
        )
        SELECT count(DISTINCT pid) FILTER (WHERE pid <> :holder),
               count(DISTINCT pid) FILTER (WHERE locktype = 'advisory')
        FROM lock_chain
    ''')
    async with s.factory() as observer:
        for _ in range(300):
            assert all(not request.done() for request in pending), '请求已结束，未能同时观察到等待'
            waiting, advisory = (await observer.execute(query, {'holder': holder_pid})).one()
            if (waiting, advisory) == (len(pending), advisory_waits):
                assert all(not request.done() for request in pending)
                return
            await asyncio.sleep(.05)
    raise AssertionError(f'未观察到指定事务的完整等待链，共 {waiting} 条，其中数据库咨询锁 {advisory} 条')


@pytest.mark.asyncio
async def test_concurrent_setting_updates_reject_stale_version(company):
    s = company
    other, response = await s.login(is_admin=True)
    assert response.status_code == 200
    assert (await other.get(ADMIN_RULE)).json() == (await s.admin.get(ADMIN_RULE)).json() == DEFAULT
    attempts = [RULE, RULE | dict(min_length=16, min_types=3)]
    async with s.factory() as holder:
        await lock_policy(holder, writing=True)
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = [
            asyncio.create_task(client.put(ADMIN_RULE, json=draft))
            for client, draft in zip([s.admin, other], attempts)
        ]
        try:
            await wait_for_advisory_requests(s, holder_pid, pending, advisory_waits=2)
        finally:
            await holder.rollback()
            results = await asyncio.wait_for(asyncio.gather(*pending), 30)
    assert sorted(r.status_code for r in results) == [200, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert loser.json()['code'] == 'PASSWORD_RULE_CHANGED'
    winner, draft = next((r.json(), draft) for r, draft in zip(results, attempts) if r.status_code == 200)
    assert winner == dict(enabled=draft['enabled'], min_length=draft['min_length'],
                          min_types=draft['min_types'], version=1)
    reader, response = await s.login(is_admin=True)
    assert response.status_code == 200
    readback = await reader.get(ADMIN_RULE)
    assert readback.status_code == 200 and readback.json() == winner
    print('PASSWORD_RULE_CONCURRENT two_waiting=true statuses=200,409 independent_readback=true version=1')


@pytest.mark.asyncio
async def test_password_waiting_on_setting_uses_newly_committed_requirements(company):
    s = company
    staff, response = await s.login()
    assert response.status_code == 200
    before = await account_snapshot(s)
    changing = None
    async with s.factory() as holder:
        await holder.execute(select(User.id).where(User.id == s.aid).with_for_update())
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        setting = asyncio.create_task(s.admin.put(ADMIN_RULE, json=RULE))
        try:
            await wait_for_holder(s, pid, setting)
            changing = asyncio.create_task(staff.post(CHANGE, json={
                'old_password': s.password, 'new_password': FEW_TYPES,
            }))
            await wait_for_advisory_requests(s, pid, [setting, changing], advisory_waits=1)
        finally:
            await holder.rollback()
            jobs = [setting] + ([changing] if changing else [])
            results = await asyncio.wait_for(asyncio.gather(*jobs), 30)
    assert [r.status_code for r in results] == [200, 422]
    assert results[1].json()['code'] == 'PASSWORD_COMPANY_RULE'
    assert await account_snapshot(s) == before
    assert (await staff.get(USER_RULE)).json() == results[0].json()
    print('PASSWORD_RULE_PENDING_PASSWORD observed_database_wait=true saved_rule=200 older_requirement_rejected=422 original_account_unchanged=true')
