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
        async with s.factory() as db:
            reviews = (await db.scalars(select(AttendancePeriodReview.id).where(AttendancePeriodReview.employee_id == employee))).all()
            revisions = (await db.scalars(select(AttendancePeriodRevision.id).where(
                AttendancePeriodRevision.review_id.in_(reviews)).order_by(AttendancePeriodRevision.id.desc()))).all()
            for model in (AttendancePeriodDecision, AttendancePeriodResponse):
                await db.execute(delete(model).where(model.revision_id.in_(revisions)))
            for revision_id in revisions:
                await db.execute(delete(AttendancePeriodRevision).where(AttendancePeriodRevision.id == revision_id))
            await db.execute(delete(AttendancePeriodReview).where(AttendancePeriodReview.id.in_(reviews)))
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(lock_ids)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(lock_ids)))
            for model in (DailyAttendance, ShiftSchedule):
                await db.execute(delete(model).where(model.employee_id == employee))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(shifts)))
            await db.commit()
