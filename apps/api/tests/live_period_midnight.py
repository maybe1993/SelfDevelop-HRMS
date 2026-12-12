"""PERIOD-02 真实上海跨日选做检查。

仅在服务器专用隔离库与 Redis 上单独安排一轮。不改系统时钟，也不替换应用日期函数。
在上海时间 23:55:00 至 23:57:59 启动，23:59:45 前完成首轮取证。
在现有隔离运行器中只读挂载到 /app/tests/ 后，用实际隔离库名执行：

    HRMS_PERIOD_MIDNIGHT_DATABASE=isolated pytest -q -s /app/tests/live_period_midnight.py

未指定库名时在夹具开始前跳过。等待使用单调时钟限制为最多 320 秒，
跨日后 20 秒内须观测到新日期。此用例通过现有 ASGI 夹具检查真实应用路由。
"""
import asyncio
from datetime import datetime, time, timedelta
import json
import os
import sys
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.session import invalidate_sessions_for_users
from app.models.attendance import DailyAttendance
from app.models.system import DataScopeRule, Employee, Role, RolePermission, User, UserRole
from tests.test_attendance_period_review import LOCKS, MANAGE, OWN, cleanup_period_reviews, ok
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401


SHANGHAI = ZoneInfo('Asia/Shanghai')
OPT_IN = 'HRMS_PERIOD_MIDNIGHT_DATABASE'
MAX_WAIT_SECONDS = 320
POST_WINDOW_SECONDS = 20
START_WINDOW = (time(23, 55), time(23, 58))
PRE_BUFFER = timedelta(seconds=15)

pytestmark = pytest.mark.skipif(not os.environ.get(OPT_IN), reason='单独的真实跨日验收未启用')


@pytest.fixture(autouse=True)
def midnight_window():
    if sys.platform != 'linux':
        pytest.skip('仅在服务器隔离运行器安排真实跨日')
    expected = os.environ[OPT_IN]
    database = make_url(get_settings().DATABASE_URL).database
    if (expected != 'isolated' or database != expected
            or make_url(get_settings().DATABASE_URL).host != 'isolated-db'
            or make_url(get_settings().REDIS_URL).host != 'isolated-redis'):
        pytest.fail('真实跨日验收必须指定与配置一致的本轮隔离库名')
    now = datetime.now(SHANGHAI)
    if not START_WINDOW[0] <= now.time() < START_WINDOW[1]:
        pytest.skip('请于上海时间 23:55:00 至 23:57:59 单独启动')
    return datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=SHANGHAI)


async def observed_clock(s):
    start = datetime.now(SHANGHAI)
    async with s.factory() as db:
        db_clock = await db.scalar(text('SELECT clock_timestamp()'))
    finish = datetime.now(SHANGHAI)
    assert start - timedelta(seconds=3) <= db_clock <= finish + timedelta(seconds=3), (
        '应用运行器与隔离数据库的实际时间未对齐'
    )
    return finish, db_clock.astimezone(SHANGHAI)


async def wait_for_real_midnight(midnight):
    loop = asyncio.get_running_loop()
    start_wall, start_tick = datetime.now(SHANGHAI), loop.time()
    assert start_wall < midnight, '首轮读回以后必须仍处在原截止日'
    expires = start_tick + min(MAX_WAIT_SECONDS, (midnight - start_wall).total_seconds() + POST_WINDOW_SECONDS)
    while True:
        now, tick = datetime.now(SHANGHAI), loop.time()
        assert abs((now - start_wall).total_seconds() - (tick - start_tick)) <= 5, (
            '等待期间出现系统时间突然变化，本轮无法作为真实跨日证据'
        )
        if now >= midnight:
            assert now < midnight + timedelta(seconds=POST_WINDOW_SECONDS)
            return round(tick - start_tick, 3)
        assert tick < expires, '等待上海实际跨日超时'
        await asyncio.sleep(min(2, expires - tick))


@pytest.mark.asyncio
async def test_period_review_observes_real_shanghai_midnight_and_locks_one_employee(
    midnight_window, contract_directory_reads,
):
    await exercise_period(contract_directory_reads, midnight_window, wait_for_real_midnight)


async def exercise_period(s, midnight, cross_date):
    live = cross_date is wait_for_real_midnight
    due_date = midnight.date() - timedelta(days=1)
    work_date = due_date - timedelta(days=3)
    employee, other_employee = s.cd_people
    attendance_permissions = ['attendance:read', 'attendance:write']
    actor_roles = {
        'department': ('dept', attendance_permissions),
        'company': ('company', attendance_permissions),
        'worker': ('self', ['portal:access']),
    }
    role_ids, user_ids, usernames, shift_ids = {}, {}, {}, []

    async def login(label):
        client = s.client()
        ok(await client.post('/api/v1/auth/login', json={'username': usernames[label], 'password': s.password}))
        client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
        assert client.cookies.get('session_id')
        me = ok(await client.get('/api/v1/auth/me'))
        assert me['user_id'] == user_ids[label] and me['is_super'] is False
        assert me['data_scope_unrestricted'] is (label == 'company')
        role = 'worker' if label == 'other' else label
        assert set(me['permissions']) == set(actor_roles[role][1])
        return client

    async def assign(minutes, people):
        shift_id = ok(await s.a.post('/api/v1/attendance/shifts', json={
            'code': uuid4().hex[:12], 'name': f'跨日合成{minutes}分钟班',
            'start_minute': 480, 'end_minute': 480 + minutes, 'punch_required': False,
        }), 201)['id']
        shift_ids.append(shift_id)
        ok(await s.a.post('/api/v1/attendance/schedule/assign', json={'items': [
            {'employee_id': person, 'work_date': str(work_date), 'shift_id': shift_id} for person in people
        ]}))
        ok(await s.a.post('/api/v1/attendance/calculate', json={
            'employee_ids': people, 'start_date': str(work_date), 'end_date': str(work_date),
        }))

    async def publish(client, person, reason, prior=None):
        return ok(await client.post(f'{MANAGE}/publish', json={
            'employee_id': person, 'start_date': str(work_date), 'end_date': str(work_date),
            'deadline': str(due_date), 'reason': reason, 'request_id': str(uuid4()),
            'expected_revision_id': prior,
        }))

    async def due_states(client):
        result = ok(await client.get(MANAGE, params={'due_only': True, 'page_size': 100}))
        return {row['id']: row['state'] for row in result['items'] if row['id'] in review_ids}

    async def sample_locks(client):
        return [row for row in ok(await client.get(LOCKS)) if set(row['employee_ids']) & {employee, other_employee}]

    async def daily_records():
        async with s.factory() as db:
            rows = (await db.execute(select(DailyAttendance.__table__).where(
                DailyAttendance.employee_id.in_((employee, other_employee)),
                DailyAttendance.work_date == work_date))).mappings()
            result = {row['employee_id']: dict(row) for row in rows}
        assert set(result) == {employee, other_employee}
        return result

    try:
        for label, (scope, permissions) in actor_roles.items():
            role_ids[label] = ok(await s.a.post('/api/v1/rbac/roles', json={
                'code': 'midnight_' + uuid4().hex[:16], 'name': f'跨日验收合成角色 {label}',
                'data_scope_type': scope, 'permission_codes': permissions,
            }), 201)['id']

        async with s.factory.begin() as db:
            clerk = Employee(employee_no=f'{s.cd_prefix}-LIVE', name='同部门演示考勤管理员',
                             department_id=s.cd_departments[0], status='active')
            db.add(clerk)
            await db.flush()
            s.cd_people.append(clerk.id)
            password_hash = (await db.get(User, s.uid)).password_hash
            for label, person, role in (
                ('department', clerk.id, 'department'), ('company', None, 'company'),
                ('worker', employee, 'worker'), ('other', other_employee, 'worker'),
            ):
                username = 'midnight_' + uuid4().hex[:16]
                user = User(username=username, employee_id=person, status='active',
                            must_change_password=False, password_hash=password_hash)
                db.add(user)
                await db.flush()
                db.add(UserRole(user_id=user.id, role_id=role_ids[role]))
                usernames[label], user_ids[label] = username, user.id

        department, company, worker, other = [await login(label) for label in usernames]
        await assign(480, [employee, other_employee])
        original = await publish(department, employee, '跨日前首次发布原考勤摘要')
        comparison = await publish(company, other_employee, '跨日前发布另一员工摘要')
        review_id, other_review_id = original['id'], comparison['id']
        review_ids = {review_id, other_review_id}
        assert original['published_by'] == user_ids['department']
        assert original['summary']['actual_minutes'] == comparison['summary']['actual_minutes'] == 480
        feedback = ok(await worker.post(f'{OWN}/{review_id}/respond', json={
            'revision_id': original['revision_id'], 'action': 'feedback', 'comment': '请核对实际四小时班次',
        }))
        assert feedback['state'] == 'feedback' and await due_states(company) == {review_id: 'feedback'}
        await assign(240, [employee])
        corrected = await publish(department, employee, '按原异议更正摘要', original['revision_id'])
        assert corrected['state'] == 'waiting' and corrected['id'] == review_id
        current, old = ok(await worker.get(f'{OWN}/{review_id}/history'))
        [second_waiting] = ok(await other.get(f'{OWN}/{other_review_id}/history'))
        assert current['revision_id'] == corrected['revision_id']
        assert current['previous_revision_id'] == old['revision_id'] == original['revision_id']
        assert [item['summary']['actual_minutes'] for item in (current, old, second_waiting)] == [240, 480, 480]
        assert old['superseded'] and old['response'] == feedback['response']
        assert second_waiting['state'] == current['state'] == 'waiting'
        assert current['can_respond'] and second_waiting['can_respond']
        assert await due_states(department) == await due_states(company) == {}
        assert await sample_locks(company) == []
        original_dailies = await daily_records()
        if live:
            before, db_before = await observed_clock(s)
            assert before.date() == db_before.date() == due_date
            assert before <= midnight - PRE_BUFFER, '准备未在上海时间 23:59:45 前完成，请改天单独复验'
            print(json.dumps({'proof': 'PERIOD_02_LIVE_MIDNIGHT_BEFORE', 'app_clock': before.isoformat(),
                              'db_clock': db_before.isoformat(), 'deadline': due_date.isoformat(),
                              'waiting': 2, 'in_due_list': 0, 'locks': 0}), flush=True)

        elapsed = await cross_date(midnight)
        if live:
            after, db_after = await observed_clock(s)
            assert after.date() == db_after.date() == midnight.date()
            assert after < midnight + timedelta(seconds=POST_WINDOW_SECONDS)
        expected = {review_id: 'overdue', other_review_id: 'overdue'}
        assert await due_states(department) == {review_id: 'overdue'}
        assert await due_states(company) == expected
        first_overdue = {**current, 'state': 'overdue', 'can_respond': False}
        second_overdue = {**second_waiting, 'state': 'overdue', 'can_respond': False}
        assert ok(await worker.get(f'{OWN}/{review_id}/history')) == [first_overdue, old]
        assert ok(await other.get(f'{OWN}/{other_review_id}/history')) == [second_overdue]
        assert await sample_locks(company) == [] and await daily_records() == original_dailies
        if live:
            print(json.dumps({'proof': 'PERIOD_02_LIVE_MIDNIGHT_AFTER', 'app_clock': after.isoformat(),
                              'db_clock': db_after.isoformat(), 'wait_seconds': elapsed,
                              'in_due_list': 2, 'locks': 0}), flush=True)

        lock_body = {'revision_id': corrected['revision_id'], 'response_id': None,
                     'action': 'lock', 'reason': '实际跨日到期后按人锁定'}
        denied = await department.post(f'{MANAGE}/{review_id}/decision', json=lock_body)
        assert denied.status_code == 404
        employee_readback, other_readback, company_readback = [
            await login(label) for label in ('worker', 'other', 'company')
        ]
        assert employee_readback.cookies['session_id'] != worker.cookies['session_id']
        assert other_readback.cookies['session_id'] != other.cookies['session_id']
        assert company_readback.cookies['session_id'] != company.cookies['session_id']
        assert ok(await employee_readback.get(f'{OWN}/{review_id}/history')) == [first_overdue, old]
        assert ok(await other_readback.get(f'{OWN}/{other_review_id}/history')) == [second_overdue]
        assert await due_states(company_readback) == expected
        assert await sample_locks(company_readback) == [] and await daily_records() == original_dailies

        decided = ok(await company_readback.post(f'{MANAGE}/{review_id}/decision', json=lock_body))
        verifier, response = await s.login(is_admin=True)
        ok(response)
        [period_lock] = await sample_locks(verifier)
        assert decided['state'] == period_lock['state'] == 'locked' and period_lock['employee_ids'] == [employee]
        assert period_lock['start_date'] == period_lock['end_date'] == str(work_date)
        assert period_lock['history'][-1]['actor_id'] == user_ids['company']
        locked, previous = ok(await verifier.get(f'{MANAGE}/{review_id}/history'))
        assert locked['decision']['lock_id'] == decided['decision']['lock_id'] == period_lock['id']
        assert locked['decision']['actor_id'] == user_ids['company'] and not locked['decision']['reused_lock']
        assert locked['response'] is None and previous['response'] == feedback['response']
        assert await due_states(verifier) == {other_review_id: 'overdue'}
        assert ok(await (await login('other')).get(f'{OWN}/{other_review_id}/history')) == [second_overdue]
        assert await daily_records() == original_dailies
        if live:
            print(json.dumps({'proof': 'PERIOD_02_LIVE_MIDNIGHT_RESULT', 'denied_status': denied.status_code,
                              'readback_after_denial_matches': True, 'employees_locked': 1,
                              'other_employee_still_due': True, 'daily_records_unchanged': True}), flush=True)
    finally:
        await cleanup_period_reviews(s, [employee, other_employee], shift_ids)
        await invalidate_sessions_for_users(s.redis, list(user_ids.values()))
        async with s.factory.begin() as db:
            for model, column, ids in (
                (UserRole, UserRole.user_id, user_ids), (User, User.id, user_ids),
                (DataScopeRule, DataScopeRule.role_id, role_ids), (RolePermission, RolePermission.role_id, role_ids),
                (Role, Role.id, role_ids),
            ):
                await db.execute(delete(model).where(column.in_(list(ids.values()))))
