"""服务器真实登录核对周期摘要、员工回复、到期处理及原锁定。"""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import AttendanceShift, DailyAttendance, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.attendance_period_review import (
    AttendancePeriodDecision, AttendancePeriodResponse, AttendancePeriodReview, AttendancePeriodRevision,
)
from app.models.system import Employee
from app.services import attendance_period_review as service
from app.services.employment_cutoffs import shanghai_today
from tests.rbac_client import patch_role, patch_user
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login


MANAGE = '/api/v1/attendance/settings/period-reviews'
OWN = '/api/v1/my/attendance/period-reviews'
LOCKS = '/api/v1/attendance/settings/period-locks'


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def cleanup_period_reviews(s, employee_ids, shift_ids):
    employee_ids = set(employee_ids)
    async with s.factory() as db:
        reviews = (await db.scalars(select(AttendancePeriodReview.id).where(
            AttendancePeriodReview.employee_id.in_(employee_ids)))).all()
        revisions = (await db.scalars(select(AttendancePeriodRevision.id).where(
            AttendancePeriodRevision.review_id.in_(reviews)).order_by(AttendancePeriodRevision.id.desc()))).all()
        for model in (AttendancePeriodDecision, AttendancePeriodResponse):
            await db.execute(delete(model).where(model.revision_id.in_(revisions)))
        for revision_id in revisions:
            await db.execute(delete(AttendancePeriodRevision).where(AttendancePeriodRevision.id == revision_id))
        await db.execute(delete(AttendancePeriodReview).where(AttendancePeriodReview.id.in_(reviews)))
        locks = (await db.scalars(select(AttendanceLock))).all()
        lock_ids = [row.id for row in locks if employee_ids.intersection(row.employee_ids)]
        await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(lock_ids)))
        await db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(lock_ids)))
        for model in (DailyAttendance, ShiftSchedule):
            await db.execute(delete(model).where(model.employee_id.in_(employee_ids)))
        await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(shift_ids)))
        await db.commit()


@pytest.mark.asyncio
async def test_employee_feedback_correction_expiry_and_existing_lock(contract_directory_reads, monkeypatch):
    s = contract_directory_reads
    employee, other = s.cd_people
    today = shanghai_today()
    first, second, third = [today - timedelta(days=n) for n in (4, 3, 2)]
    shifts = []
    lock_ids = []

    async def publish(day, name, *, expected=None, request_id=None):
        body = {'employee_id': employee, 'start_date': str(day), 'end_date': str(day),
                'deadline': str(today), 'reason': name, 'request_id': request_id or str(uuid4()),
                'expected_revision_id': expected}
        return ok(await s.a.post(f'{MANAGE}/publish', json=body))

    def assignment(day, shift):
        return {'employee_id': employee, 'work_date': str(day), 'shift_id': shift}

    async def assign(days):
        ok(await s.a.post('/api/v1/attendance/schedule/assign', json={'items': [
            assignment(day, shift) for day, shift in days]}))
        ok(await s.a.post('/api/v1/attendance/calculate', json={'employee_ids': [employee],
            'start_date': str(min(day for day,_ in days)), 'end_date': str(max(day for day,_ in days))}))

    def reply(row, action, comment=None):
        return {'revision_id': row['revision_id'], 'action': action, 'comment': comment}

    def decision(row, action, reason):
        return {'revision_id': row['revision_id'], 'response_id': row['response']['id'] if row['response'] else None,
                'action': action, 'reason': reason}

    async def read_dailies():
        async with s.factory() as db:
            rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == employee))).all()
            return sorted((row.id, row.work_date, row.actual_minutes, row.updated_at) for row in rows)

    async def owned_locks():
        async with s.factory() as db:
            return [row.id for row in (await db.scalars(select(AttendanceLock).order_by(AttendanceLock.id))).all() if employee in row.employee_ids]

    try:
        for hours in (8, 4):
            shifts.append(ok(await s.a.post('/api/v1/attendance/shifts', json={
                'code':uuid4().hex[:12], 'name':f'演示{hours}小时班', 'start_minute':480,
                'end_minute':480+hours*60, 'punch_required':False}), 201)['id'])
        await assign([(day, shifts[0]) for day in (first,second,third)])
        initial = await read_dailies()
        request_id = str(uuid4())
        a = await publish(first, '首版员工核对', request_id=request_id)
        assert a == await publish(first, '首版员工核对', request_id=request_id)
        assert a['summary']['actual_minutes'] == 480
        b = await publish(second, '核对已有锁定的日期')
        c = await publish(third, '过期后记录办理决定')
        old_lock = ok(await s.a.post(LOCKS, json={'name':'原锁定练习', 'employee_ids':[employee],
            'start_date':str(second),'end_date':str(second),'reason':'原流程锁定'}), 201)
        lock_ids.append(old_lock['id'])
        assert await read_dailies() == initial

        worker = await role_login(s, ['portal:access'], {})
        mine = ok(await worker.get(OWN))
        assert {row['id'] for row in mine['items']} == {a['id'],b['id'],c['id']}
        assert 'employee_id' not in mine['items'][0]
        assert (await worker.get(MANAGE)).status_code == 403
        note = reply(a, 'feedback', '实际排班为四小时，请核对')
        rejected = ok(await worker.post(f'{OWN}/{a["id"]}/respond', json=note))
        assert rejected['state'] == 'feedback'
        assert rejected == ok(await worker.post(f'{OWN}/{a["id"]}/respond', json=note))
        assert (await worker.post(f'{OWN}/{a["id"]}/respond', json=reply(a, 'confirmed'))).status_code == 409
        before_due = ok(await s.a.get(MANAGE, params={'due_only': True}))
        assert [row['id'] for row in before_due['items']] == [a['id']]
        assert await owned_locks() == lock_ids

        assert (await patch_user(s.a, s.uid, {'employee_id':other})).status_code == 200
        outsider = await role_login(s, ['portal:access'], {})
        assert ok(await outsider.get(OWN))['total'] == 0
        assert (await outsider.get(f'{OWN}/{a["id"]}/history')).status_code == 404
        assert (await outsider.post(f'{OWN}/{a["id"]}/respond', json=note)).status_code == 404
        assert (await patch_user(s.a, s.uid, {'employee_id':employee})).status_code == 200

        await assign([(first, shifts[1])])
        stale = await s.a.post(f'{MANAGE}/{a["id"]}/decision', json=decision(rejected, 'lock', '未更正'))
        assert stale.status_code == 409
        a2 = await publish(first, '按原反馈更正班次', expected=a['revision_id'])
        assert a2['summary']['actual_minutes'] == 240 and a2['previous_revision_id'] == a['revision_id']
        worker = await role_login(s, ['portal:access'], {})
        assert (await worker.post(f'{OWN}/{a["id"]}/respond', json=reply(a, 'confirmed'))).status_code == 409
        confirmed = ok(await worker.post(f'{OWN}/{a["id"]}/respond', json=reply(a2, 'confirmed')))
        assert confirmed['state'] == 'confirmed'
        versions = ok(await worker.get(f'{OWN}/{a["id"]}/history'))
        assert [row['summary']['actual_minutes'] for row in versions] == [240, 480]
        assert versions[1]['superseded'] and not versions[1]['can_respond']
        assert versions[1]['response']['comment'] == note['comment']

        assert (await patch_role(s.a, s.rid, {'data_scope_type':'dept'})).status_code == 200
        scoped = await role_login(s, ['attendance:read','attendance:write'], {})
        assert ok(await scoped.get(MANAGE))['total'] == 3
        assert (await scoped.post(f'{MANAGE}/publish', json={'employee_id':other,'start_date':str(first),
            'end_date':str(first),'deadline':str(today),'reason':'越界经办','request_id':str(uuid4())})).status_code == 404
        locking = decision(confirmed, 'lock', '员工确认后锁定')
        assert (await scoped.post(f'{MANAGE}/{a["id"]}/decision', json=locking)).status_code == 404
        locked = ok(await s.a.post(f'{MANAGE}/{a["id"]}/decision', json=locking))
        assert locked['state'] == 'locked' and not locked['decision']['reused_lock']
        lock_ids.append(locked['decision']['lock_id'])
        assert locked == ok(await s.a.post(f'{MANAGE}/{a["id"]}/decision', json=locking))

        monkeypatch.setattr(service, 'shanghai_today', lambda: today + timedelta(days=1))
        worker = await role_login(s, ['portal:access'], {})
        overdue = ok(await s.a.get(MANAGE, params={'due_only': True}))
        assert {row['id'] for row in overdue['items']} == {b['id'],c['id']}
        assert await owned_locks() == lock_ids
        assert (await worker.post(f'{OWN}/{b["id"]}/respond', json=reply(b, 'confirmed'))).status_code == 409
        reused = ok(await s.a.post(f'{MANAGE}/{b["id"]}/decision', json=decision(b, 'lock', '到期沿用原锁定')))
        assert reused['state'] == 'locked' and reused['decision']['lock_id'] == old_lock['id']
        assert reused['decision']['reused_lock']
        scoped = await role_login(s, ['attendance:read','attendance:write'], {})
        kept = ok(await scoped.post(f'{MANAGE}/{c["id"]}/decision', json=decision(c, 'keep', '到期待补核对')))
        assert kept['state'] == 'kept' and kept['decision']['lock_id'] is None
        assert ok(await scoped.get(MANAGE, params={'due_only': True}))['total'] == 0
        assert await owned_locks() == lock_ids
    finally:
        await cleanup_period_reviews(s, [employee], shifts)


@pytest.mark.asyncio
async def test_company_attendance_manager_publishes_and_locks_with_department_history(contract_directory_reads):
    s = contract_directory_reads
    employee, other = s.cd_people
    today = shanghai_today()
    work_date = str(today - timedelta(days=3))
    default_publish = {
        'start_date': work_date, 'end_date': work_date, 'deadline': str(today + timedelta(days=1)),
    }
    permissions = ['attendance:read', 'attendance:write']
    shift_ids = []

    def publish_body(employee_id, reason, *, expected_revision_id=None):
        return {
            **default_publish, 'employee_id': employee_id, 'reason': reason,
            'request_id': str(uuid4()), 'expected_revision_id': expected_revision_id,
        }

    async def read_sample_state(own_id, other_id):
        verifier, login = await s.login(is_admin=True)
        assert login.status_code == 200
        assert ok(await verifier.get('/api/v1/auth/me'))['user_id'] == s.aid
        own_history = ok(await verifier.get(f'{MANAGE}/{own_id}/history'))
        other_history = ok(await verifier.get(f'{MANAGE}/{other_id}/history'))
        due = ok(await verifier.get(MANAGE, params={'due_only': True, 'page_size': 100}))['items']
        sample_due = [row for row in due if row['id'] in {own_id, other_id}]
        locks = [row for row in ok(await verifier.get(LOCKS))
                 if employee in row['employee_ids'] or other in row['employee_ids']]
        return own_history, other_history, sample_due, locks

    try:
        shift = ok(await s.a.post('/api/v1/attendance/shifts', json={
            'code': uuid4().hex[:12], 'name': '周期权限演示班', 'start_minute': 480,
            'end_minute': 960, 'punch_required': False,
        }), 201)
        shift_ids.append(shift['id'])
        ok(await s.a.post('/api/v1/attendance/schedule/assign', json={'items': [
            {'employee_id': person_id, 'work_date': work_date, 'shift_id': shift['id']}
            for person_id in s.cd_people
        ]}))
        ok(await s.a.post('/api/v1/attendance/calculate', json={
            'employee_ids': s.cd_people, 'start_date': work_date, 'end_date': work_date,
        }))

        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
        company = await role_login(s, permissions, {})
        own = ok(await company.post(f'{MANAGE}/publish', json=publish_body(employee, '首部门考勤核对')))
        outside = ok(await company.post(f'{MANAGE}/publish', json=publish_body(other, '跨部门考勤核对')))
        own_id, other_id = own['id'], outside['id']
        assert [own['employee_id'], outside['employee_id']] == [employee, other]
        assert own['published_by'] == outside['published_by'] == s.uid
        assert own['summary']['actual_minutes'] == outside['summary']['actual_minutes'] == 480

        worker = await role_login(s, ['portal:access'], {})
        confirmed = ok(await worker.post(f'{OWN}/{own_id}/respond', json={
            'revision_id': own['revision_id'], 'action': 'confirmed',
        }))
        assert confirmed['state'] == 'confirmed'

        ok(await patch_user(s.a, s.uid, {'employee_id': other}))
        worker = await role_login(s, ['portal:access'], {})
        feedback = ok(await worker.post(f'{OWN}/{other_id}/respond', json={
            'revision_id': outside['revision_id'], 'action': 'feedback', 'comment': '请核对原班次',
        }))
        assert feedback['state'] == 'feedback'
        ok(await patch_user(s.a, s.uid, {'employee_id': employee}))

        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
        scoped = await role_login(s, permissions, {})
        [own_history] = ok(await scoped.get(f'{MANAGE}/{own_id}/history'))
        assert own_history['employee_id'] == employee
        assert own_history['revision_id'] == own['revision_id']
        assert own_history['response'] == confirmed['response']
        assert (await scoped.get(f'{MANAGE}/{other_id}/history')).status_code == 404
        visible = ok(await scoped.get(MANAGE))
        assert [row['id'] for row in visible['items']] == [own_id]

        before = await read_sample_state(own_id, other_id)
        own_before, other_before, due_before, locks_before = before
        assert own_before == [own_history]
        assert other_before[0]['response'] == feedback['response']
        assert [row['id'] for row in due_before] == [other_id]
        assert locks_before == []

        correction = publish_body(other, '越界更正', expected_revision_id=outside['revision_id'])
        assert (await scoped.post(f'{MANAGE}/publish', json=correction)).status_code == 404
        assert await read_sample_state(own_id, other_id) == before

        decision_url = f'{MANAGE}/{own_id}/decision'
        decision = {
            'revision_id': own['revision_id'], 'response_id': confirmed['response']['id'],
            'action': 'lock', 'reason': '员工确认后锁定',
        }
        assert (await scoped.post(decision_url, json=decision)).status_code == 404
        assert await read_sample_state(own_id, other_id) == before

        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'company'}))
        company = await role_login(s, permissions, {})
        locked = ok(await company.post(decision_url, json=decision))
        assert locked['state'] == 'locked'
        assert locked['decision']['actor_id'] == s.uid
        own_after, other_after, due_after, [period_lock] = await read_sample_state(own_id, other_id)
        assert own_after[0]['decision']['lock_id'] == locked['decision']['lock_id'] == period_lock['id']
        assert own_after[0]['response'] == confirmed['response']
        assert period_lock['employee_ids'] == [employee]
        assert period_lock['start_date'] == period_lock['end_date'] == work_date
        assert period_lock['state'] == 'locked'
        assert period_lock['history'][-1]['actor_id'] == s.uid
        assert (other_after, due_after) == (other_before, due_before)
    finally:
        await cleanup_period_reviews(s, s.cd_people, shift_ids)


@pytest.mark.asyncio
async def test_department_manager_publishes_and_corrects_with_read_only_history(contract_directory_reads):
    s = contract_directory_reads
    employee = s.cd_people[0]
    today = shanghai_today()
    work_date = str(today - timedelta(days=3))
    write_permissions = ['attendance:read', 'attendance:write']
    shift_ids = []

    async def department_login(permissions):
        ok(await patch_user(s.a, s.uid, {'employee_id': colleague.id}))
        client = await role_login(s, permissions, {})
        me = ok(await client.get('/api/v1/auth/me'))
        assert me['user_id'] == s.uid and me['employee_id'] == colleague.id != employee
        assert set(me['permissions']) == set(permissions)
        assert not me['data_scope_unrestricted']
        return client

    async def assign_shift(minutes):
        shift_id = ok(await s.a.post('/api/v1/attendance/shifts', json={
            'code': uuid4().hex[:12], 'name': f'周期部门角色演示{minutes}分钟班',
            'start_minute': 480, 'end_minute': 480 + minutes, 'punch_required': False,
        }), 201)['id']
        shift_ids.append(shift_id)
        ok(await s.a.post('/api/v1/attendance/schedule/assign', json={'items': [
            {'employee_id': employee, 'work_date': work_date, 'shift_id': shift_id},
        ]}))
        ok(await s.a.post('/api/v1/attendance/calculate', json={
            'employee_ids': [employee], 'start_date': work_date, 'end_date': work_date,
        }))

    async def publish(client, reason, expected_revision_id=None):
        return ok(await client.post(f'{MANAGE}/publish', json={
            'employee_id': employee, 'start_date': work_date, 'end_date': work_date,
            'deadline': str(today + timedelta(days=1)), 'reason': reason,
            'request_id': str(uuid4()), 'expected_revision_id': expected_revision_id,
        }))

    async with s.factory.begin() as db:
        colleague = Employee(employee_no=f'{s.cd_prefix}-ATT', name='同部门考勤合成员工',
                             department_id=s.cd_departments[0], status='active')
        db.add(colleague)
        await db.flush()
        s.cd_people.append(colleague.id)

    try:
        ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept'}))
        await assign_shift(480)
        manager = await department_login(write_permissions)
        original = await publish(manager, '发布同部门员工考勤摘要')
        assert original['employee_id'] == employee and original['published_by'] == s.uid
        assert original['previous_revision_id'] is None and original['state'] == 'waiting'
        assert original['summary']['actual_minutes'] == 480

        ok(await patch_user(s.a, s.uid, {'employee_id': employee}))
        worker = await role_login(s, ['portal:access'], {})
        comment = '请核对四小时班次'
        feedback = ok(await worker.post(f'{OWN}/{original["id"]}/respond', json={
            'revision_id': original['revision_id'], 'action': 'feedback', 'comment': comment,
        }))
        assert feedback['state'] == 'feedback'
        assert feedback['response']['comment'] == comment

        await assign_shift(240)
        manager = await department_login(write_permissions)
        corrected = await publish(manager, '按员工反馈更正同部门班次', original['revision_id'])
        assert corrected['id'] == original['id']
        assert corrected['previous_revision_id'] == original['revision_id']
        assert corrected['summary']['actual_minutes'] == 240

        reader = await department_login(['attendance:read'])
        current, superseded = ok(await reader.get(f'{MANAGE}/{original["id"]}/history'))
        assert [row['employee_id'] for row in (current, superseded)] == [employee, employee]
        assert [row['published_by'] for row in (current, superseded)] == [s.uid, s.uid]
        assert current['revision_id'] == corrected['revision_id'] != original['revision_id']
        assert current['previous_revision_id'] == superseded['revision_id'] == original['revision_id']
        assert current['state'] == 'waiting' and current['response'] is None
        assert [row['summary']['actual_minutes'] for row in (current, superseded)] == [240, 480]
        assert [row['superseded'] for row in (current, superseded)] == [False, True]
        assert superseded['response'] == feedback['response']
        assert current['decision'] is None and superseded['decision'] is None
        assert all(employee not in row['employee_ids'] for row in ok(await s.a.get(LOCKS)))
    finally:
        await cleanup_period_reviews(s, [employee], shift_ids)
