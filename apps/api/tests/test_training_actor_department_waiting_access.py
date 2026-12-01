"""本人正常调部门而角色未改时，培训维护必须使用当前人员范围；仅服务器运行。"""
import asyncio
import json
from copy import deepcopy
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.hr import LifecycleEvent, TransferRecord
from app.models.system import Employee, User
from app.models.training import TrainingCourse, TrainingEnrollment, TrainingPlan
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer, login_role, wait_for_holder


async def department_case_state(s):
    criteria = [
        (TrainingCourse, TrainingCourse.id == s.course),
        (TrainingPlan, TrainingPlan.id == s.plan),
        (TrainingEnrollment, TrainingEnrollment.plan_id == s.plan),
        (Employee, Employee.id.in_(s.people)),
        (LifecycleEvent, LifecycleEvent.employee_id == s.people[0]),
        (TransferRecord, TransferRecord.employee_id == s.people[0]),
    ]
    result = {}
    async with s.factory() as db:
        for model, condition in criteria:
            rows = (await db.scalars(select(model).where(condition))).all()
            result[model.__tablename__] = {row.id: {column.name: deepcopy(getattr(row, column.name))
                for column in model.__table__.columns} for row in rows}
    return result


def assert_transfer_only(s, before, after, reason):
    """管理员正常调动只改本人部门并追加两类流水；旧流水及目标员工全部保持。"""
    expected = deepcopy(before)
    actor = s.people[0]
    expected['employee'][actor]['department_id'] = s.departments[1]
    expected['employee'][actor]['updated_at'] = after['employee'][actor]['updated_at']
    for table in ['lifecycle_event', 'transfer_record']:
        new = set(after[table]) - set(before[table])
        assert len(new) == 1
        key = next(iter(new))
        row = after[table][key]
        assert (row['employee_id'], row['effective_date'], row['department_before'], row['department_after'],
            row['position_before'], row['position_after'], row['reason']) == (
            actor, date(2026, 12, 1), s.departments[0], s.departments[1], None, None, reason)
        if table == 'lifecycle_event':
            assert (row['action'], row['status_before'], row['status_after']) == ('transfer', 'active', 'active')
        else:
            assert row['transfer_type'] == 'transfer'
        expected[table][key] = row
    assert after == expected


def assert_training_change_only(s, operation, entry_id, response, before, after):
    expected = deepcopy(before)
    table = 'training_enrollment'
    if operation == 'enroll':
        new_id = response.json()['enrollment_id']
        assert set(after[table]) - set(before[table]) == {new_id}
        row = after[table][new_id]
        assert (row['plan_id'], row['employee_id'], row['status'], row['score']) == (
            s.plan, s.people[1], 'enrolled', None)
        expected[table][new_id] = row
    else:
        expected[table][entry_id].update(status='completed', score=89,
            updated_at=after[table][entry_id]['updated_at'])
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['enroll', 'record'])
@pytest.mark.parametrize('change', ['none', 'transfer_actor'])
async def test_training_uses_current_actor_department_after_target_wait(training_writer, operation, change):
    s = training_writer
    reason = '本人部门范围合成核对-' + uuid4().hex[:16]
    actor, target = s.people[0], s.people[1]
    entry_id = None
    if operation == 'record':
        async with s.factory() as db:
            entry = TrainingEnrollment(plan_id=s.plan, employee_id=target, status='enrolled', score=None)
            db.add(entry)
            await db.commit()
            entry_id = entry.id
    worker = await login_role(s, ['training:read', 'training:write'], 'dept')
    original_cookie = worker.cookies.get('session_id')
    assert original_cookie
    async with s.factory() as db:
        original_version = await db.scalar(select(User.session_version).where(User.id == s.uid))
    listing = await worker.get(f'/api/v1/training/plans/{s.plan}/enrollments')
    assert listing.status_code == 200
    assert {row['employee_id'] for row in listing.json()} == (
        {actor, target} if operation == 'record' else {actor})
    before = await department_case_state(s)
    if operation == 'enroll':
        model, key = Employee, target
        path = f'/api/v1/training/plans/{s.plan}/enroll?employee_id={target}'
    else:
        model, key = TrainingEnrollment, entry_id
        path = f'/api/v1/training/enrollments/{entry_id}/record?status=completed&score=89'
    holder = s.factory()
    pending = None
    transferred = before
    try:
        await holder.begin()
        await holder.execute(select(model.id).where(model.id == key).with_for_update())
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(worker.post(path, json={}))
        try:
            await wait_for_holder(s, pid, pending)
            if change == 'transfer_actor':
                moved = await s.admin.post(f'/api/v1/hr/employees/{actor}/lifecycle', json={
                    'action': 'transfer', 'effective_date': '2026-12-01',
                    'department_id': s.departments[1], 'reason': reason})
                assert moved.status_code == 200
                transferred = await department_case_state(s)
                assert_transfer_only(s, before, transferred, reason)
            current = await worker.get('/api/v1/auth/me')
            assert current.status_code == 200, '正常调动使原登录失效，尚不能用作缓存范围反例'
            assert worker.cookies.get('session_id') == original_cookie
            async with s.factory() as db:
                assert await db.scalar(select(User.session_version).where(User.id == s.uid)) == original_version
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await department_case_state(s)
        print(json.dumps(dict(proof='TRAINING_CURRENT_ACTOR_DEPARTMENT', operation=operation, change=change,
            status=response.status_code, original_cookie_still_valid=True, session_version_unchanged=True,
            training_records_unchanged=after['training_enrollment'] == transferred['training_enrollment'])))
        if change == 'transfer_actor':
            assert response.status_code == 404
            assert after == transferred
        else:
            assert response.status_code == (201 if operation == 'enroll' else 200)
            assert_training_change_only(s, operation, entry_id, response, before, after)
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            try:
                await asyncio.wait_for(pending, 30)
            except Exception:
                pass
        # 只删本次正常调动新产生且带唯一原因的两类流水，不按员工一口气删历史。
        async with s.factory() as db:
            for model in [LifecycleEvent, TransferRecord]:
                ids = list((await db.scalars(select(model.id).where(
                    model.employee_id == actor, model.reason == reason))).all())
                if ids:
                    await db.execute(delete(model).where(model.id.in_(ids), model.employee_id == actor,
                        model.reason == reason))
            await db.commit()
