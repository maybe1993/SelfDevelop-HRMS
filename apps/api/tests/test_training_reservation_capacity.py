"""审批保留名额、正式报名与两种报名方式的服务器检查。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.api.auth import ApiError
from app.models.approval import FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.system import User
from app.core.security import hash_password
from app.models.training import TrainingEnrollment, TrainingPlan, TrainingPlanCourse, TrainingReservation
from app.services import training_reservations as seats
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401


@pytest_asyncio.fixture
async def approval_plan(training_writer):
    s = training_writer
    unique = uuid4().hex[:12]
    body = dict(title='培训审批名额核对', course_id=s.course,
                training_date=str(date.today() + timedelta(days=10)), capacity=2, approval_required=True)
    created = await s.admin.post('/api/v1/training/plans', json=body)
    assert created.status_code == 201, created.text
    pid = created.json()['plan_id']
    assert (await s.admin.post(f'/api/v1/training/plans/{pid}/publish')).status_code == 200
    async with s.factory() as db:
        template = FlowTemplate(business_type='seat-' + unique, name='合成培训审批')
        db.add(template)
        await db.flush()
        version = FlowTemplateVersion(template_id=template.id, version=1, definition={})
        db.add(version)
        await db.flush()
        users = [User(username=f'seats-{unique}-{i}', employee_id=eid, status='active',
                      password_hash=hash_password(uuid4().hex)) for i, eid in enumerate(s.people[1:])]
        db.add_all(users)
        await db.flush()
        user_ids = [user.id for user in users]
        flows = [FlowInstance(business_type='training', business_id=str(uuid4()), applicant_id=actor,
                              template_version_id=version.id, idempotency_key=str(uuid4()), status='pending',
                              form_snapshot=dict(training_plan_id=pid, applicant_employee_id=eid))
                 for eid, actor in zip([*s.people, s.people[0]], [s.uid, *user_ids, s.uid])]
        db.add_all(flows)
        await db.flush()
        tids = [flow.id for flow in flows]
        template_id = template.id
        await db.commit()
    try:
        yield s, pid, tids
    finally:
        async with s.factory() as db:
            await db.execute(delete(TrainingReservation).where(TrainingReservation.plan_id == pid))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(tids)))
            await db.execute(delete(User).where(User.id.in_(user_ids)))
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == template_id))
            await db.execute(delete(FlowTemplate).where(FlowTemplate.id == template_id))
            await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.plan_id == pid))
            await db.execute(delete(TrainingPlanCourse).where(TrainingPlanCourse.plan_id == pid))
            await db.execute(delete(TrainingPlan).where(TrainingPlan.id == pid))
            await db.commit()


async def action(s, flow_id, fn):
    async with s.factory() as db:
        await fn(db, await db.get(FlowInstance, flow_id))
        await db.commit()


async def catalog(s, pid):
    response = await s.worker.get('/api/v1/my/training/catalog')
    assert response.status_code == 200
    return next(row for row in response.json() if row['plan_id'] == pid)


@pytest.mark.asyncio
async def test_held_seat_is_not_enrollment_or_exam_access(approval_plan):
    s, pid, ids = approval_plan
    await action(s, ids[0], seats.reserve)
    await action(s, ids[0], seats.reserve)
    row = await catalog(s, pid)
    assert row['approval_required'] and row['seats_left'] == 1
    assert row['reservation_status'] == 'held' and not row['enrolled_by_me']
    path = f'/api/v1/my/training/catalog/{pid}'
    for response in [await s.worker.post(path + '/self-enroll'), await s.worker.get(path + '/exam'),
                     await s.worker.post(path + '/exam/submit', json={'answers': {}}),
                     await s.admin.post(f'/api/v1/training/plans/{pid}/enroll', params={'employee_id': s.people[1]})]:
        assert response.status_code == 409, response.text
    await action(s, ids[0], seats.confirm)
    await action(s, ids[0], seats.confirm)
    row = await catalog(s, pid)
    assert row['seats_left'] == 1 and row['reservation_status'] is None and row['enrolled_by_me']
    async with s.factory() as db:
        entries = (await db.scalars(select(TrainingEnrollment.id).where(TrainingEnrollment.plan_id == pid))).all()
        hold = await db.scalar(select(TrainingReservation).where(TrainingReservation.instance_id == ids[0]))
        assert entries == [hold.enrollment_id] and hold.status == 'confirmed'


@pytest.mark.asyncio
async def test_returned_seat_can_be_used_by_next_applicant(approval_plan):
    s, pid, ids = approval_plan
    await action(s, ids[0], seats.reserve)
    with pytest.raises(ApiError):
        await action(s, ids[3], seats.reserve)
    await action(s, ids[1], seats.reserve)
    with pytest.raises(ApiError):
        await action(s, ids[2], seats.reserve)
    path = f'/api/v1/training/plans/{pid}'
    for update in [{'approval_required': False}, {'capacity': 1}]:
        assert (await s.admin.put(path, json=update)).status_code == 409
    assert (await s.admin.delete(path)).status_code == 409
    await action(s, ids[0], seats.release)
    await action(s, ids[0], seats.release)
    assert (await catalog(s, pid))['seats_left'] == 1
    await action(s, ids[2], seats.reserve)
    assert (await catalog(s, pid))['seats_left'] == 0
    with pytest.raises(ApiError):
        await action(s, ids[0], seats.confirm)
    await action(s, ids[1], seats.release)
    await action(s, ids[2], seats.release)
    await action(s, ids[0], seats.reserve)
    assert (await catalog(s, pid))['seats_left'] == 1
    await action(s, ids[0], seats.release)
    assert (await s.admin.put(path, json={'approval_required': False})).status_code == 200
    assert (await s.worker.post(f'/api/v1/my/training/catalog/{pid}/self-enroll')).status_code == 201
    async with s.factory() as db:
        records = (await db.scalars(select(TrainingReservation.status).where(
            TrainingReservation.instance_id == ids[0]))).all()
        assert records == ['released', 'released']

@pytest.mark.asyncio
async def test_changed_employee_binding_keeps_original_seat_pending(approval_plan):
    s, pid, ids = approval_plan
    await action(s, ids[0], seats.reserve)
    try:
        async with s.factory() as db:
            user = await db.get(User, s.uid)
            user.employee_id = None
            await db.commit()
        with pytest.raises(ApiError, match='对应关系'):
            await action(s, ids[0], seats.confirm)
        async with s.factory() as db:
            hold = await db.scalar(select(TrainingReservation).where(TrainingReservation.instance_id == ids[0]))
            assert hold.status == 'held' and hold.enrollment_id is None
            assert await seats.enrollment(db, pid, s.people[0]) is None
    finally:
        async with s.factory() as db:
            user = await db.get(User, s.uid)
            user.employee_id = s.people[0]
            await db.commit()
