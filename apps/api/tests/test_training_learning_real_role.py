"""在服务器用正常角色核对培训学习办理、计划设置及保存范围。"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app.models.training import TrainingEnrollment
from app.models.training_learning import (
    TrainingCheckIn,
    TrainingLearningAssignment,
    TrainingLearningPlanPolicy,
    TrainingLearningRecord,
)
from app.services.training_learning import SHANGHAI
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_learning import ok
from tests.test_training_write_access import login_role, training_writer  # noqa: F401


@pytest.mark.asyncio
async def test_department_training_manager_only_changes_enrollments_in_scope(training_writer):
    s = training_writer
    async with s.factory.begin() as db:
        colleague = TrainingEnrollment(plan_id=s.plan, employee_id=s.people[1], status='enrolled')
        db.add(colleague)
        await db.flush()
        colleague_entry = colleague.id
    local = f'/api/v1/training/enrollments/{colleague_entry}/learning'
    outside = f'/api/v1/training/enrollments/{s.foreign_entry}/learning'
    policy_path = f'/api/v1/training/plans/{s.plan}/learning-policy'
    now = datetime.now(SHANGHAI)
    begins = now - timedelta(hours=2)
    policy = {
        'check_in_starts_at': begins.isoformat(),
        'check_in_ends_at': (now - timedelta(hours=1)).isoformat(),
    }
    assignment = {
        'target_minutes': 20,
        'due_on': (now.date() + timedelta(days=1)).isoformat(),
        'requires_attendance': True,
    }
    correction = {'attendance_on': begins.date().isoformat(), 'note': '核对所在部门签到后补登'}
    review = {'effective_minutes': 20, 'note': '已检查学习时间'}

    async def get(client, path):
        response = await client.get(path)
        assert response.status_code == 200, response.text
        return response.json()

    try:
        saved = await s.admin.put(policy_path, json=policy)
        assert saved.status_code == 200, saved.text
        outside_before = await get(s.admin, outside)
        policy_before = await get(s.admin, policy_path)

        reader = await login_role(s, ['training:read'], 'dept')
        assert (await get(reader, local))['assignment'] is None
        assert (await reader.get(outside)).status_code == 404
        refused = await reader.put(local, json=assignment)
        assert refused.status_code == 403, refused.text
        assert (await get(s.admin, local))['assignment'] is None

        manager = await login_role(s, ['training:read', 'training:write'], 'dept')
        assert not (await get(manager, '/api/v1/auth/me'))['is_super']
        assert not (await get(manager, policy_path))['can_configure']
        assert (await manager.put(policy_path, json={})).status_code == 403
        assert (await manager.put(outside, json=assignment)).status_code == 404
        assert (await manager.post(outside + '/check-in-correction', json=correction)).status_code == 404

        configured = await manager.put(local, json=assignment)
        assert configured.status_code == 200, configured.text
        assignment_id = configured.json()['assignment']['id']
        # 直接准备已申报的合成学习记录；复核、补登及完成由正常岗位接口办理。
        async with s.factory.begin() as db:
            record = TrainingLearningRecord(
                assignment_id=assignment_id,
                study_on=now.date(),
                reported_minutes=30,
                detail='已提交的学习记录',
                submitted_by=s.aid,
            )
            db.add(record)
            await db.flush()
            record_id = record.id

        denied_review = await manager.post(f'{outside}/records/{record_id}/review', json=review)
        assert denied_review.status_code == 404, denied_review.text
        assert (await get(s.admin, local))['records'][0]['status'] == 'pending'
        confirmed = await manager.post(f'{local}/records/{record_id}/review', json=review)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()['effective_minutes'] == 20
        assert (await manager.post(local + '/complete')).status_code == 409
        signed = await manager.post(local + '/check-in-correction', json=correction)
        assert signed.status_code == 200, signed.text
        assert signed.json()['check_in']['note'] == correction['note']
        assert (await manager.post(outside + '/complete')).status_code == 404
        completed = await manager.post(local + '/complete')
        assert completed.status_code == 200, completed.text

        independent, login = await s.login()
        assert login.status_code == 200
        detail = await get(independent, local)
        assert detail['assignment']['completed_at']
        assert detail['records'][0]['status'] == 'confirmed'
        assert detail['check_in']['note'] == correction['note']
        assert await get(s.admin, outside) == outside_before
        assert await get(s.admin, policy_path) == policy_before
        async with s.factory() as db:
            assert (await db.get(TrainingLearningAssignment, assignment_id)).completed_by == s.uid
            assert (await db.get(TrainingLearningRecord, record_id)).reviewed_by == s.uid
    finally:
        async with s.factory.begin() as db:
            enrollments = [colleague_entry, s.foreign_entry]
            assignments = select(TrainingLearningAssignment.id).where(
                TrainingLearningAssignment.enrollment_id.in_(enrollments)
            )
            await db.execute(delete(TrainingLearningRecord).where(
                TrainingLearningRecord.assignment_id.in_(assignments)
            ))
            await db.execute(delete(TrainingLearningAssignment).where(
                TrainingLearningAssignment.enrollment_id.in_(enrollments)
            ))
            await db.execute(delete(TrainingCheckIn).where(TrainingCheckIn.enrollment_id.in_(enrollments)))
            await db.execute(delete(TrainingLearningPlanPolicy).where(TrainingLearningPlanPolicy.plan_id == s.plan))


@pytest.mark.asyncio
async def test_only_company_training_writer_can_save_plan_learning_policy(training_writer):
    s = training_writer
    path = f'/api/v1/training/plans/{s.plan}/learning-policy'
    start = datetime.now(SHANGHAI).replace(microsecond=0) + timedelta(days=1)
    policy = {
        'check_in_starts_at': start.isoformat(),
        'check_in_ends_at': (start + timedelta(hours=1)).isoformat(),
        'certificate_enabled': True,
        'certificate_requires_minutes': False,
        'certificate_requires_check_in': True,
        'certificate_requires_exam': False,
    }
    replacement = {
        **policy,
        'check_in_ends_at': (start + timedelta(hours=2)).isoformat(),
        'certificate_requires_minutes': True,
    }

    async def read_from_other_account():
        verifier, login = await s.login(is_admin=True)
        ok(login)
        assert ok(await verifier.get('/api/v1/auth/me'))['user_id'] == s.aid
        return ok(await verifier.get(path))

    async def policy_audit():
        async with s.factory() as db:
            row = await db.get(TrainingLearningPlanPolicy, s.plan)
            assert row is not None
            return row.changed_by, row.changed_at

    try:
        write_permissions = ['training:read', 'training:write']
        writer = await login_role(s, write_permissions, 'company')
        identity = ok(await writer.get('/api/v1/auth/me'))
        assert identity['user_id'] == s.uid and not identity['is_super']
        assert set(identity['permissions']) == set(write_permissions)
        assert ok(await writer.get(path))['can_configure'] is True

        saved = ok(await writer.put(path, json=policy))
        assert saved == {**policy, 'can_configure': True}
        assert await read_from_other_account() == saved
        original_audit = await policy_audit()
        assert original_audit[0] == s.uid

        for permissions, scope in [(write_permissions, 'dept'), (['training:read'], 'company')]:
            limited = await login_role(s, permissions, scope)
            identity = ok(await limited.get('/api/v1/auth/me'))
            assert identity['user_id'] == s.uid and not identity['is_super']
            assert set(identity['permissions']) == set(permissions)
            assert ok(await limited.get(path)) == {**policy, 'can_configure': False}
            denied = await limited.put(path, json=replacement)
            assert denied.status_code == 403, denied.text
            assert await read_from_other_account() == saved
            assert await policy_audit() == original_audit
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(TrainingLearningPlanPolicy).where(TrainingLearningPlanPolicy.plan_id == s.plan))
