"""普通员工真实Cookie读取跨月公出+仅假别豁免结果；准备身份与读取身份分开。"""
from copy import deepcopy
import secrets

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.api.deps import get_current_principal
from app.core.security import hash_password
from app.core.session import invalidate_session
from app.main import app
from app.models.attendance import DailyAttendance
from app.models.system import Permission, Role, RolePermission, User, UserRole
from tests.test_public_outing_preview import preview_sample, public, completion, requests_sample, sample
from tests.test_public_exempt_cross_month import (
    START, END, unchanged_business,
    test_cross_month_public_exempt_leave_and_single_cards_only_count_proved_union as arrange_cross_month,
)


def good(response):
    assert response.status_code == 200, response.text
    return response.json()


async def daily_snapshot(s):
    rows = (await s.db.scalars(select(DailyAttendance).order_by(DailyAttendance.id)
        .execution_options(populate_existing=True))).all()
    return [deepcopy({c.name: getattr(row, c.name) for c in DailyAttendance.__table__.columns}) for row in rows]


@pytest_asyncio.fixture
async def real_cookie_cross_month(preview_sample):
    s = preview_sample
    # 仅复用已受测的可信审批/启用/90分钟结果准备；不把其中模拟身份当实际登录验收。
    await arrange_cross_month(s)
    eid = s.people[0].id
    foreign = s.people[1].id
    for day, minutes in [(START, 7), (END, 23)]:
        s.db.add(DailyAttendance(employee_id=foreign, work_date=day, standard_minutes=480,
            actual_minutes=minutes, exceptions='foreign-cookie-sentinel'))
    role = Role(code=s.prefix+'cookie-role', name='合成仅员工自助角色', data_scope_type='company',
        is_super=False, field_visibility={}, status='active')
    s.db.add(role)
    permission = await s.db.scalar(select(Permission).where(Permission.code == 'portal:access'))
    if permission is None:
        permission = Permission(code='portal:access', name='员工自助', module='portal')
        s.db.add(permission)
    await s.db.flush()
    password = secrets.token_hex(16)
    user = User(username=s.prefix+'own-cookie', password_hash=hash_password(password), employee_id=eid,
        status='active', must_change_password=False)
    s.db.add(user)
    await s.db.flush()
    s.db.add_all([RolePermission(role_id=role.id, permission_id=permission.id), UserRole(user_id=user.id, role_id=role.id)])
    await s.db.flush()
    # 与accounts采用同样的真实User/Role、密码哈希及auth/login流程；只使用本外层事务的数据库会话。
    # 不组合accounts独立factory，否则其连接看不到尚未提交的审批/员工行，可能等待外层FK事务。
    s.cookie_identity = dict(username=user.username, password=password, employee_id=eid, user_id=user.id, foreign_id=foreign)
    yield s


@pytest.mark.asyncio
async def test_real_company_role_cookie_keeps_cross_month_public_exempt_result_self_only(real_cookie_cross_month):
    s = real_cookie_cross_month
    identity = s.cookie_identity
    business_before, daily_before = await unchanged_business(s), await daily_snapshot(s)
    # 从本行起，不能再覆盖身份解析依赖；读取必须依赖正常登录签发的Redis会话与Cookie。
    app.dependency_overrides.pop(get_current_principal)
    assert get_current_principal not in app.dependency_overrides
    sid = None
    try:
        login = await s.client.post('/api/v1/auth/login', json=dict(
            username=identity['username'], password=identity['password']))
        sid = s.client.cookies.get('session_id')
        if sid:
            s.session_ids = getattr(s, 'session_ids', []) + [sid]
        good(login)
        assert sid and s.client.cookies.get('csrf_token')
        s.client.headers['X-CSRF-Token'] = s.client.cookies.get('csrf_token')
        me = good(await s.client.get('/api/v1/auth/me'))
        assert me['user_id'] == identity['user_id'] and me['employee_id'] == identity['employee_id']
        assert not me['is_super'] and me['permissions'] == ['portal:access']
        assert me['data_scope_unrestricted'] and not me['must_change_password']
        for period, day in [('2026-11', START), ('2026-12', END)]:
            assert get_current_principal not in app.dependency_overrides
            own = good(await s.client.get('/api/v1/my/attendance/summary', params=dict(period=period)))
            assert [row['work_date'] for row in own['days']] == [str(day)]
            value = own['days'][0]
            assert value['actual_minutes'] == 0 and value['attendance_result']['actual_minutes'] == 90
            assert value['attendance_result']['unproved_minutes'] == 390
            assert value['attendance_result']['is_missing_punch'] and not value['attendance_result']['is_absent']
            assert own['summary']['worked_days'] == 1 and own['summary']['missing_punch_days'] == 1
            # 即使角色范围是全公司，员工端仍忽略别人编号，不能换成已存在的7/23分钟哨兵记录。
            requested_foreign = good(await s.client.get('/api/v1/my/attendance/summary', params=dict(
                period=period, employee_id=identity['foreign_id'])))
            assert requested_foreign == own
            assert 'foreign-cookie-sentinel' not in str(requested_foreign)
        # 同时证明403来自实际功能权限，而非CSRF错误或伪造的Principal。
        for path, params, permission in [
            ('/api/v1/attendance/records', dict(start_date=str(START), end_date=str(END)), 'attendance:read'),
            ('/api/v1/attendance/public-attendance', {}, 'attendance:write'),
            ('/api/v1/attendance/exempt-execution', {}, 'attendance:write'),
            ('/api/v1/attendance/settings/period-locks', {}, 'attendance:write'),
        ]:
            denied = await s.client.get(path, params=params)
            assert denied.status_code == 403 and denied.json()['permission'] == permission, denied.text
        denied = await s.client.post('/api/v1/attendance/calculate', json=dict(
            employee_ids=[identity['employee_id']], start_date=str(START), end_date=str(END), use_schedule=True))
        assert denied.status_code == 403 and denied.json()['permission'] == 'attendance:calculate', denied.text
        assert await unchanged_business(s) == business_before and await daily_snapshot(s) == daily_before
        good(await s.client.post('/api/v1/auth/logout', json={}))
        assert (await s.client.get('/api/v1/my/attendance/summary', params=dict(period='2026-11'))).status_code == 401
    finally:
        if sid:
            await invalidate_session(s.redis, sid)
        s.client.cookies.clear()
        s.client.headers.pop('X-CSRF-Token', None)
