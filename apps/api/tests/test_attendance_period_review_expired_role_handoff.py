"""核对截止后的考勤异议、更正版和逐人锁定在普通角色之间的交接。"""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.core.session import invalidate_sessions_for_users
from app.models.attendance import DailyAttendance
from app.models.system import DataScopeRule, Employee, Role, RolePermission, User, UserRole
from app.services import attendance_period_review
from app.services.employment_cutoffs import shanghai_today
from tests.test_attendance_period_review import LOCKS, MANAGE, OWN, cleanup_period_reviews, ok
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads


@pytest.mark.asyncio
async def test_expired_feedback_handoff_to_company_manager_locks_only_one_employee(
    contract_directory_reads, monkeypatch,
):
    s = contract_directory_reads
    employee, other_employee = s.cd_people
    today = shanghai_today()
    work_date = today - timedelta(days=3)
    attendance_permissions = ['attendance:read', 'attendance:write']
    actor_roles = {
        'dept': ('dept', attendance_permissions),
        'company': ('company', attendance_permissions),
        'worker': ('self', ['portal:access']),
    }
    role_ids, user_ids, usernames = {}, {}, {}
    shift_ids = []

    async def login(actor):
        client = s.client()
        ok(await client.post('/api/v1/auth/login', json={
            'username': usernames[actor], 'password': s.password,
        }))
        client.headers['X-CSRF-Token'] = client.cookies.get('csrf_token')
        assert client.cookies.get('session_id')
        assert ok(await client.get('/api/v1/auth/me'))['user_id'] == user_ids[actor]
        return client

    async def assign(minutes, employee_ids):
        shift_id = ok(await s.a.post('/api/v1/attendance/shifts', json={
            'code': uuid4().hex[:12], 'name': f'周期交接合成{minutes}分钟班',
            'start_minute': 480, 'end_minute': 480 + minutes, 'punch_required': False,
        }), 201)['id']
        shift_ids.append(shift_id)
        ok(await s.a.post('/api/v1/attendance/schedule/assign', json={'items': [
            {'employee_id': employee_id, 'work_date': str(work_date), 'shift_id': shift_id}
            for employee_id in employee_ids
        ]}))
        ok(await s.a.post('/api/v1/attendance/calculate', json={
            'employee_ids': employee_ids, 'start_date': str(work_date), 'end_date': str(work_date),
        }))

    async def publish(client, employee_id, deadline, reason, prior=None):
        return ok(await client.post(f'{MANAGE}/publish', json={
            'employee_id': employee_id, 'start_date': str(work_date), 'end_date': str(work_date),
            'deadline': str(deadline), 'reason': reason, 'request_id': str(uuid4()),
            'expected_revision_id': prior,
        }))

    async def due_states(client):
        result = ok(await client.get(MANAGE, params={'due_only': True, 'page_size': 100}))
        return {row['id']: row['state'] for row in result['items'] if row['id'] in review_ids}

    async def sample_locks(client):
        return [row for row in ok(await client.get(LOCKS)) if set(row['employee_ids']) & {employee, other_employee}]

    async def daily_records():
        async with s.factory() as db:
            rows = (await db.scalars(select(DailyAttendance).where(
                DailyAttendance.employee_id.in_([employee, other_employee]),
                DailyAttendance.work_date == work_date,
            ))).all()
            assert {row.employee_id for row in rows} == {employee, other_employee}
            return {row.employee_id: {column.name: getattr(row, column.name)
                    for column in DailyAttendance.__table__.columns} for row in rows}

    try:
        for label, (scope, permissions) in actor_roles.items():
            role_ids[label] = ok(await s.a.post('/api/v1/rbac/roles', json={
                'code': 'period_' + uuid4().hex[:16], 'name': f'考勤交接合成角色 {label}',
                'data_scope_type': scope, 'permission_codes': permissions,
            }), 201)['id']

        async with s.factory.begin() as db:
            colleague = Employee(employee_no=f'{s.cd_prefix}-PR', name='同部门考勤合成经办',
                                 department_id=s.cd_departments[0], status='active')
            db.add(colleague)
            await db.flush()
            s.cd_people.append(colleague.id)
            password_hash = (await db.get(User, s.uid)).password_hash
            for label, employee_id, role in (
                ('dept', colleague.id, 'dept'), ('company', None, 'company'),
                ('worker', employee, 'worker'), ('other', other_employee, 'worker'),
            ):
                username = 'period_' + uuid4().hex[:16]
                user = User(username=username, employee_id=employee_id, status='active',
                            must_change_password=False, password_hash=password_hash)
                db.add(user)
                await db.flush()
                db.add(UserRole(user_id=user.id, role_id=role_ids[role]))
                usernames[label], user_ids[label] = username, user.id

        department, company, worker, other = [await login(actor) for actor in usernames]
        for actor, client, expected_employee, unrestricted in (
            ('dept', department, colleague.id, False), ('company', company, None, True),
            ('worker', worker, employee, False), ('other', other, other_employee, False),
        ):
            me = ok(await client.get('/api/v1/auth/me'))
            assert not me['is_super'] and me['employee_id'] == expected_employee
            assert me['data_scope_unrestricted'] is unrestricted
            assert set(me['permissions']) == set(actor_roles['worker' if actor == 'other' else actor][1])

        monkeypatch.setattr(attendance_period_review, 'shanghai_today', lambda: today)
        await assign(480, [employee, other_employee])
        original = await publish(department, employee, today, '部门发布原考勤摘要')
        comparison = await publish(company, other_employee, today, '另一员工同日考勤摘要')
        review_id, other_review_id = original['id'], comparison['id']
        review_ids = {review_id, other_review_id}
        assert original['published_by'] == user_ids['dept']
        assert original['summary']['actual_minutes'] == comparison['summary']['actual_minutes'] == 480
        assert {row['id'] for row in ok(await other.get(OWN))['items']} == {other_review_id}
        feedback = ok(await worker.post(f'{OWN}/{review_id}/respond', json={
            'revision_id': original['revision_id'], 'action': 'feedback', 'comment': '请核对实际四小时班次',
        }))
        assert feedback['state'] == 'feedback'
        assert await due_states(company) == {review_id: 'feedback'}

        next_day = today + timedelta(days=1)
        monkeypatch.setattr(attendance_period_review, 'shanghai_today', lambda: next_day)
        assert await due_states(department) == {review_id: 'feedback'}
        assert await due_states(company) == {review_id: 'feedback', other_review_id: 'overdue'}
        other_history = ok(await other.get(f'{OWN}/{other_review_id}/history'))
        assert len(other_history) == 1 and other_history[0]['state'] == 'overdue'
        assert other_history[0]['response'] is None and other_history[0]['decision'] is None
        original_dailies = await daily_records()

        await assign(240, [employee])
        corrected = await publish(department, employee, next_day, '截止后按员工异议更正', original['revision_id'])
        assert corrected['id'] == review_id and corrected['published_by'] == user_ids['dept']
        current, old = ok(await worker.get(f'{OWN}/{review_id}/history'))
        assert current['state'] == 'waiting' and current['can_respond']
        assert current['revision_id'] == corrected['revision_id']
        assert current['previous_revision_id'] == old['revision_id'] == original['revision_id']
        assert [row['summary']['actual_minutes'] for row in (current, old)] == [240, 480]
        assert old['superseded'] and old['response'] == feedback['response']
        assert await due_states(company) == {other_review_id: 'overdue'}

        monkeypatch.setattr(attendance_period_review, 'shanghai_today', lambda: next_day + timedelta(days=1))
        assert await due_states(department) == {review_id: 'overdue'}
        assert await due_states(company) == {review_id: 'overdue', other_review_id: 'overdue'}
        current, old = ok(await worker.get(f'{OWN}/{review_id}/history'))
        before_lock = await daily_records()
        assert before_lock[employee]['actual_minutes'] == 240
        assert before_lock[other_employee] == original_dailies[other_employee]
        assert await sample_locks(company) == []

        body = {'revision_id': corrected['revision_id'], 'response_id': None,
                'action': 'lock', 'reason': '更正版截止后按人锁定'}
        assert (await department.post(f'{MANAGE}/{review_id}/decision', json=body)).status_code == 404
        worker_after_denial = await login('worker')
        company_after_denial = await login('company')
        assert ok(await worker_after_denial.get(f'{OWN}/{review_id}/history')) == [current, old]
        assert await due_states(company_after_denial) == {review_id: 'overdue', other_review_id: 'overdue'}
        assert await sample_locks(company_after_denial) == []
        assert await daily_records() == before_lock
        locked = ok(await company_after_denial.post(f'{MANAGE}/{review_id}/decision', json=body))

        verifier, response = await s.login(is_admin=True)
        ok(response)
        assert ok(await verifier.get('/api/v1/auth/me'))['user_id'] == s.aid
        [period_lock] = await sample_locks(verifier)
        assert locked['state'] == period_lock['state'] == 'locked'
        assert period_lock['employee_ids'] == [employee]
        assert period_lock['start_date'] == period_lock['end_date'] == str(work_date)
        assert period_lock['history'][-1]['actor_id'] == user_ids['company']
        saved, previous = ok(await verifier.get(f'{MANAGE}/{review_id}/history'))
        assert saved['decision']['lock_id'] == locked['decision']['lock_id'] == period_lock['id']
        assert saved['decision']['actor_id'] == user_ids['company'] and not saved['decision']['reused_lock']
        assert saved['response'] is None and previous['response'] == feedback['response']
        assert await due_states(verifier) == {other_review_id: 'overdue'}
        other = await login('other')
        assert ok(await other.get(f'{OWN}/{other_review_id}/history')) == other_history
        assert await daily_records() == before_lock
    finally:
        await cleanup_period_reviews(s, [employee, other_employee], shift_ids)
        await invalidate_sessions_for_users(s.redis, list(user_ids.values()))
        async with s.factory.begin() as db:
            for model, column, ids in (
                (UserRole, UserRole.user_id, user_ids), (User, User.id, user_ids),
                (DataScopeRule, DataScopeRule.role_id, role_ids),
                (RolePermission, RolePermission.role_id, role_ids), (Role, Role.id, role_ids),
            ):
                await db.execute(delete(model).where(column.in_(list(ids.values()))))
