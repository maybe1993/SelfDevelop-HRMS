"""在隔离服务器使用真实登录核对培训任务、课时和独立绩效事实。"""
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.system import Employee
from app.models.training import (
    ExamPaper, ExamQuestion, PlanExamPaper, TrainingCourse, TrainingEnrollment, TrainingExamAttempt, TrainingPlan, TrainingPlanCourse,
)
from app.models.training_learning import (
    TrainingCertificate, TrainingCheckIn, TrainingCourseResource, TrainingLearningAssignment, TrainingLearningRecord,
)
from app.services.training_learning import SHANGHAI, business_date, review_due_training_certificates, training_learning_facts
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest_asyncio.fixture
async def learning(accounts):
    s = accounts
    s.manager, response = await s.login(is_admin=True)
    ok(response)
    tag = 'L' + uuid4().hex[:14]
    s.today = business_date()
    async with s.factory() as db:
        own = Employee(employee_no=tag+'A', name='学习任务员工', status='active')
        peer = Employee(employee_no=tag+'B', name='其他员工', status='active')
        course = TrainingCourse(code=tag, name='培训学习课', status='published')
        db.add_all([own, peer, course])
        await db.flush()
        plan = TrainingPlan(course_id=course.id, title='培训计划', training_date=s.today, status='published')
        paper = ExamPaper(course_id=course.id, title='培训试卷', question_ids='[]', seed=1)
        db.add_all([plan, paper])
        await db.flush()
        own_entry = TrainingEnrollment(plan_id=plan.id, employee_id=own.id)
        peer_entry = TrainingEnrollment(plan_id=plan.id, employee_id=peer.id)
        db.add_all([own_entry, peer_entry, PlanExamPaper(plan_id=plan.id, paper_id=paper.id)])
        await db.commit()
        s.employee, s.peer, s.course, s.plan, s.paper = own.id, peer.id, course.id, plan.id, paper.id
        s.entry, s.peer_entry = own_entry.id, peer_entry.id
    try:
        ok(await patch_role(s.manager, s.rid, {'permission_codes': ['portal:access'], 'data_scope_type': 'self'}))
        ok(await patch_user(s.manager, s.uid, {'employee_id': s.employee}))
        s.learner, response = await s.login()
        ok(response)
        s.managed = f'/api/v1/training/enrollments/{s.entry}/learning'
        s.own = f'/api/v1/my/training/learning/{s.entry}'
        yield s
    finally:
        ok(await patch_user(s.manager, s.uid, {'clear_employee': True}))
        async with s.factory() as db:
            entries = [s.entry, s.peer_entry]
            assignments = select(TrainingLearningAssignment.id).where(TrainingLearningAssignment.enrollment_id.in_(entries))
            for table in (TrainingCertificate, TrainingCheckIn):
                await db.execute(delete(table).where(table.enrollment_id.in_(entries)))
            await db.execute(delete(TrainingLearningRecord).where(TrainingLearningRecord.assignment_id.in_(assignments)))
            await db.execute(delete(TrainingLearningAssignment).where(TrainingLearningAssignment.enrollment_id.in_(entries)))
            await db.execute(delete(TrainingCourseResource).where(TrainingCourseResource.course_id == s.course))
            await db.execute(delete(TrainingExamAttempt).where(TrainingExamAttempt.plan_id == s.plan))
            await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.id.in_(entries)))
            await db.execute(delete(PlanExamPaper).where(PlanExamPaper.plan_id == s.plan))
            await db.execute(delete(TrainingPlan).where(TrainingPlan.id == s.plan))
            await db.execute(delete(ExamPaper).where(ExamPaper.id == s.paper))
            await db.execute(delete(ExamQuestion).where(ExamQuestion.course_id == s.course))
            await db.execute(delete(TrainingCourse).where(TrainingCourse.id == s.course))
            await db.execute(delete(Employee).where(Employee.id.in_([s.employee, s.peer])))
            await db.commit()


async def assign(s, minutes=20, attendance=False):
    return ok(await s.manager.put(s.managed, json={
        'target_minutes': minutes, 'due_on': (s.today+timedelta(days=7)).isoformat(),
        'requires_attendance': attendance,
    }))


def study(s, minutes=30):
    return {'study_on': s.today.isoformat(), 'minutes': minutes, 'detail': '已阅读课件并完成练习'}


@pytest.mark.asyncio
async def test_account_only_sees_explicitly_assigned_own_learning_and_links(learning):
    s = learning
    [enrollment] = ok(await s.learner.get('/api/v1/my/training/learning'))
    assert enrollment['enrollment_id'] == s.entry and enrollment['assigned_on'] is None
    own = await assign(s)
    assert own['assignment']['id'] == (await assign(s))['assignment']['id']
    assert (await s.manager.put(s.managed, json={'target_minutes': 21, 'due_on': s.today.isoformat()})).status_code == 409
    peer_managed = f'/api/v1/training/enrollments/{s.peer_entry}/learning'
    ok(await s.manager.put(peer_managed, json={'target_minutes': 20, 'due_on': s.today.isoformat()}))
    resource_path = f'/api/v1/training/courses/{s.course}/learning-resources'
    resource = ok(await s.manager.post(resource_path, json={'title': '入门课件', 'url': 'https://example.com/course.pdf'}))
    assert (await s.learner.post(resource_path, json={'title': '其他课件', 'url': 'https://example.com/'})).status_code == 403
    assert (await s.manager.post(resource_path, json={'title': '无效链接', 'url': 'file:///invalid'})).status_code == 422
    portal = ok(await s.learner.get('/api/v1/my/training/learning'))
    assert [item['enrollment_id'] for item in portal] == [s.entry]
    assert ok(await s.learner.get(s.own))['materials'] == [resource]
    assert (await s.learner.get(f'/api/v1/my/training/learning/{s.peer_entry}')).status_code == 404
    assert (await s.learner.get(s.managed)).status_code == 403


@pytest.mark.asyncio
async def test_unreviewed_minutes_do_not_count_and_daily_submission_is_not_counted_twice(learning):
    s = learning
    info = await assign(s)
    saved = ok(await s.learner.post(s.own+'/records', json=study(s)))
    assert ok(await s.learner.post(s.own+'/records', json=study(s))) == saved
    assert (await s.learner.post(s.own+'/records', json=study(s, 29))).status_code == 409
    assert (await s.learner.post(s.own+'/records', json={**study(s), 'study_on': (s.today+timedelta(days=1)).isoformat()})).status_code == 422
    assert (await s.manager.post(s.managed+'/complete')).status_code == 409
    async with s.factory() as db:
        [fact] = await training_learning_facts(db, [s.employee, s.peer, s.employee], s.today, s.today)
        assert fact == {
            'assignment_id': info['assignment']['id'], 'employee_id': s.employee, 'plan_id': s.plan,
            'assigned_on': s.today, 'completed': False, 'exam_required': True, 'exam_attempted': False,
            'exam_passed': False, 'target_minutes': 20, 'effective_minutes': 0,
        }
    review = f"{s.managed}/records/{saved['id']}/review"
    assert (await s.learner.post(review, json={'effective_minutes': 20, 'note': '无权'})).status_code == 403
    assert (await s.manager.post(review, json={'effective_minutes': 31, 'note': '超过申报'})).status_code == 422
    bounced = ok(await s.manager.post(review, json={'effective_minutes': None, 'note': '补充练习内容'}))
    assert bounced['status'] == 'rejected'
    resubmitted = ok(await s.learner.post(s.own+'/records', json={**study(s), 'detail': '补充了练习内容'}))
    assert resubmitted['id'] != saved['id']
    precise_review = f"{s.managed}/records/{resubmitted['id']}/review"
    accepted = ok(await s.manager.post(precise_review, json={'effective_minutes': 20, 'note': '按有效练习核对'}))
    assert accepted['effective_minutes'] == 20
    assert ok(await s.manager.post(precise_review, json={'effective_minutes': 20, 'note': '按有效练习核对'})) == accepted
    completed = ok(await s.manager.post(s.managed+'/complete'))
    assert completed['progress']['completed'] and completed['progress']['effective_minutes'] == 20
    assert completed['progress']['exam_required'] and not completed['progress']['exam_passed']
    async with s.factory() as db:
        [fact] = await training_learning_facts(db, [s.employee,s.peer], s.today, s.today)
        assert fact['completed'] and fact['effective_minutes'] == 20
        prior_end = s.today-timedelta(days=1)
        assert await training_learning_facts(db, [s.employee], prior_end, prior_end) == []


@pytest.mark.asyncio
async def test_exam_uses_this_employee_actual_attempt_threshold_and_period(learning):
    from datetime import datetime, timedelta
    from app.services.training_learning import SHANGHAI
    s = learning
    await assign(s)
    async with s.factory() as db:
        now = datetime.now(SHANGHAI)
        assigned_at = await db.scalar(select(TrainingLearningAssignment.assigned_at).where(
            TrainingLearningAssignment.enrollment_id == s.entry,
        ))
        db.add_all([
            TrainingExamAttempt(plan_id=s.plan, paper_id=s.paper, employee_id=s.employee, score=90,
                                passing_score=60, submitted_at=assigned_at-timedelta(microseconds=1)),
            TrainingExamAttempt(plan_id=s.plan, paper_id=s.paper, employee_id=s.peer, score=100,
                                passing_score=60, submitted_at=now),
            TrainingExamAttempt(plan_id=s.plan, paper_id=s.paper, employee_id=s.employee, score=99,
                                passing_score=None, submitted_at=now),
        ])
        await db.commit()
        [fact] = await training_learning_facts(db, [s.employee,s.peer], s.today, s.today)
        assert fact['exam_attempted'] and not fact['exam_passed']
        db.add(TrainingExamAttempt(plan_id=s.plan,paper_id=s.paper,employee_id=s.employee,score=60,
                                   passing_score=60,submitted_at=now))
        await db.commit()
        [fact] = await training_learning_facts(db, [s.employee], s.today, s.today)
        assert fact['exam_passed']


@pytest.mark.asyncio
async def test_explicit_assignment_without_exam_returns_no_exam_expectation(learning):
    s = learning
    async with s.factory() as db:
        await db.execute(delete(PlanExamPaper).where(PlanExamPaper.plan_id == s.plan))
        await db.commit()
    progress = (await assign(s))['progress']
    assert not progress['exam_required']
    assert progress['exam_attempted'] is None and progress['exam_passed'] is None
    async with s.factory() as db:
        [fact] = await training_learning_facts(db, [s.employee,s.peer], s.today, s.today)
        assert not fact['exam_required']
        assert fact['exam_attempted'] is None and fact['exam_passed'] is None


def plan_policy(s):
    return f'/api/v1/training/plans/{s.plan}/learning-policy'


def hours_window(start, end):
    return {'check_in_starts_at': start.isoformat(), 'check_in_ends_at': end.isoformat()}


@pytest.mark.asyncio
async def test_enrolled_employee_can_sign_only_in_plan_window_and_receive_one_certificate(learning):
    s = learning
    now = datetime.now(SHANGHAI)
    body = {**hours_window(now-timedelta(minutes=1), now+timedelta(minutes=15)),
            'certificate_enabled': True, 'certificate_requires_check_in': True}
    assert (await s.learner.put(plan_policy(s), json=body)).status_code == 403
    ok(await s.manager.put(plan_policy(s), json=body))
    assert (await s.learner.post(f'/api/v1/my/training/learning/{s.peer_entry}/check-in')).status_code == 404
    early_makeup = await s.manager.post(s.managed+'/check-in-correction', json={
        'attendance_on': s.today.isoformat(), 'note': '错误地提前补登',
    })
    assert early_makeup.status_code == 409
    result = ok(await s.learner.post(s.own+'/check-in'))
    assert result['assignment'] is None
    assert result['check_in']['source'] == 'employee'
    assert result['certificate']['number'].startswith('TRN-')
    assert ok(await s.learner.post(s.own+'/check-in'))['certificate'] == result['certificate']
    assert await review_due_training_certificates(s.factory) == 0
    async with s.factory() as db:
        certificates = (await db.scalars(select(TrainingCertificate).where(
            TrainingCertificate.enrollment_id == s.entry,
        ))).all()
        assert len(certificates) == 1
        assert certificates[0].issued_from == 'check_in'
        assert await training_learning_facts(db, [s.employee], s.today, s.today) == []


@pytest.mark.asyncio
async def test_makeup_preserves_operator_reason_and_exam_is_final_certificate_trigger(learning):
    s = learning
    now = datetime.now(SHANGHAI)
    await assign(s)
    all_conditions = {'certificate_enabled': True, 'certificate_requires_check_in': True,
                      'certificate_requires_minutes': True, 'certificate_requires_exam': True}
    ok(await s.manager.put(plan_policy(s), json={
        **hours_window(now-timedelta(hours=2), now-timedelta(hours=1)), **all_conditions,
    }))
    assert (await s.learner.post(s.own+'/check-in')).status_code == 409
    correction = {'attendance_on': (now-timedelta(hours=2)).date().isoformat(), 'note': '核对签到表后补登'}
    assert (await s.manager.post(s.managed+'/check-in-correction', json={**correction, 'note': '  '})).status_code == 422
    signed = ok(await s.manager.post(s.managed+'/check-in-correction', json=correction))
    assert signed['check_in']['note'] == correction['note'] and signed['check_in']['recorded_by']
    assert signed['certificate'] is None
    await s.manager.post(s.managed+'/check-in-correction', json=correction)
    reported = ok(await s.learner.post(s.own+'/records', json=study(s)))
    ok(await s.manager.post(f"{s.managed}/records/{reported['id']}/review", json={
        'effective_minutes': 20, 'note': '已核对学习分钟',
    }))
    assert ok(await s.learner.get(s.own))['certificate'] is None
    async with s.factory() as db:
        question = ExamQuestion(course_id=s.course, question_type='single', stem='培训考试？', answer='A')
        db.add(question)
        await db.flush()
        paper = await db.get(ExamPaper, s.paper)
        paper.question_ids = f'[{question.id}]'
        await db.commit()
        question_id = question.id
    exam = f'/api/v1/my/training/catalog/{s.plan}/exam/submit'
    assert ok(await s.learner.post(exam, json={'answers': {str(question_id): 'A'}}))['passed']
    issued = ok(await s.learner.get(s.own))['certificate']
    assert issued['effective_minutes'] == 20
    assert ok(await s.manager.get(s.managed))['certificate']['number'] == issued['number']
    assert await review_due_training_certificates(s.factory) == 0


@pytest.mark.asyncio
async def test_periodic_certificate_review_catches_qualified_enrollment_without_duplicate(learning):
    s = learning
    assert (await s.manager.put(plan_policy(s), json={'certificate_enabled': True})).status_code == 422
    ok(await s.manager.put(plan_policy(s), json={'certificate_enabled': True, 'certificate_requires_exam': True}))
    async with s.factory() as db:
        db.add(TrainingExamAttempt(plan_id=s.plan, paper_id=s.paper, employee_id=s.employee, score=75,
                                   passing_score=60, submitted_at=datetime.now(SHANGHAI)))
        await db.commit()
    assert await review_due_training_certificates(s.factory) == 1
    assert await review_due_training_certificates(s.factory) == 0
    locked = ok(await s.manager.get(s.managed))['certificate']
    assert locked['effective_minutes'] == 0
    async with s.factory() as db:
        issued = await db.scalar(select(TrainingCertificate).where(TrainingCertificate.enrollment_id == s.entry))
        assert issued.issued_from == 'scheduled'
        assert issued.triggering_user_id is None and issued.issue_conditions['requires_exam']


@pytest.mark.asyncio
async def test_plan_requires_only_reviewed_minutes_for_automatic_certificate(learning):
    s = learning
    await assign(s)
    ok(await s.manager.put(plan_policy(s), json={'certificate_enabled': True, 'certificate_requires_minutes': True}))
    record = ok(await s.learner.post(s.own+'/records', json=study(s)))
    path = f"{s.managed}/records/{record['id']}/review"
    body = {'effective_minutes': 20, 'note': '按做完的练习确认'}
    reviewed = ok(await s.manager.post(path, json=body))
    assert ok(await s.manager.post(path, json=body)) == reviewed
    detail = ok(await s.learner.get(s.own))
    assert detail['certificate']['effective_minutes'] == 20
    assert detail['check_in'] is None and not detail['progress']['exam_passed']
    assert await review_due_training_certificates(s.factory) == 0


@pytest.mark.asyncio
async def test_course_file_lifecycle_and_employee_access(learning):
    s = learning
    catalog = f'/api/v1/training/courses/{s.course}/learning-resources'
    data = {'title': '班前学习'}
    original = b'First training handout\n'
    file = {'file': ('Handout.txt', original, 'text/plain')}
    assert (await s.learner.post(catalog+'/files', data=data, files=file)).status_code == 403
    assert (await s.manager.post(catalog+'/files', data=data, files={'file': ('empty.txt', b'')})).status_code == 422
    item = ok(await s.manager.post(catalog+'/files', data=data, files=file))
    assert ok(await s.manager.post(catalog+'/files', data=data, files=file)) == item
    assert item['filename'] == 'Handout.txt'
    assert ok(await s.learner.get(s.own))['materials'] == [item]
    url = item['url']
    for user in (s.manager, s.learner):
        download = await user.get(url)
        assert download.status_code == 200 and download.content == original
        assert 'attachment' in download.headers['content-disposition']
        assert 'no-store' in download.headers['cache-control']
    path = catalog + '/' + str(item['id'])
    assert (await s.learner.patch(path, json={'title': '员工改名'})).status_code == 403
    assert (await s.learner.delete(path)).status_code == 403
    assert ok(await s.manager.patch(path, json={'title': '开工前阅读'}))['title'] == '开工前阅读'
    async with s.factory() as db:
        enrollment = await db.get(TrainingEnrollment, s.entry)
        enrollment.status = 'cancelled'
        await db.commit()
    assert (await s.learner.get(url)).status_code == 404
    assert (await s.manager.delete(path)).status_code == 204
    assert (await s.manager.get(url)).status_code == 404
    assert ok(await s.manager.get(catalog)) == []
    async with s.factory() as db:
        stored = (await db.execute(select(TrainingCourseResource.file_content, TrainingCourseResource.withdrawn_at)
            .where(TrainingCourseResource.id == item['id']))).one()
        assert stored.file_content == original and stored.withdrawn_at is not None


@pytest.mark.asyncio
async def test_course_file_management_with_training_roles(learning):
    s = learning
    catalog = f'/api/v1/training/courses/{s.course}/learning-resources'
    upload = f'{catalog}/files'
    auth = '/api/v1/auth/me'
    original = b'Course handout for training roles\n'
    writer_permissions = ['training:read', 'training:write']

    async def login_role(permissions):
        ok(await patch_role(s.manager, s.rid, {
            'permission_codes': permissions, 'data_scope_type': 'company',
        }))
        client, login = await s.login()
        ok(login)
        identity = ok(await client.get(auth))
        assert identity['user_id'] == s.uid and not identity['is_super']
        assert identity['data_scope_unrestricted']
        assert set(identity['permissions']) == set(permissions)
        return client

    async def download_original(client, item):
        response = await client.get(item['url'])
        assert response.status_code == 200, response.text
        assert response.content == original
        assert 'attachment' in response.headers['content-disposition']
        assert item['filename'] in response.headers['content-disposition']

    async def login_verifier():
        verifier, login = await s.login(is_admin=True)
        ok(login)
        assert ok(await verifier.get(auth))['user_id'] == s.aid
        return verifier

    async def verify_original(item):
        verifier = await login_verifier()
        assert ok(await verifier.get(catalog)) == [item]
        await download_original(verifier, item)

    writer = await login_role(writer_permissions)
    filename = 'RoleHandout.txt'
    item = ok(await writer.post(upload, data={'title': '开工培训'}, files={
        'file': (filename, original, 'text/plain'),
    }))
    assert item['course_id'] == s.course
    assert item['title'] == '开工培训' and item['filename'] == filename
    resource = f"{catalog}/{item['id']}"

    readonly = await login_role(['training:read'])
    assert ok(await readonly.get(catalog)) == [item]
    await download_original(readonly, item)

    denied = await readonly.post(upload, data={'title': '新课件'}, files={
        'file': ('NewHandout.txt', b'Another handout', 'text/plain'),
    })
    assert denied.status_code == 403, denied.text
    await verify_original(item)

    denied = await readonly.patch(resource, json={'title': '只读账号试改标题'})
    assert denied.status_code == 403, denied.text
    await verify_original(item)

    denied = await readonly.delete(resource)
    assert denied.status_code == 403, denied.text
    await verify_original(item)

    writer = await login_role(writer_permissions)
    title = '开工培训课件'
    renamed = ok(await writer.patch(resource, json={'title': title}))
    assert renamed == {**item, 'title': title}
    await verify_original(renamed)

    withdrawn = await writer.delete(resource)
    assert withdrawn.status_code == 204, withdrawn.text
    verifier = await login_verifier()
    assert ok(await verifier.get(catalog)) == []
    assert (await verifier.get(item['url'])).status_code == 404
    async with s.factory() as db:
        stored = (await db.execute(select(
            TrainingCourseResource.created_by, TrainingCourseResource.title, TrainingCourseResource.filename,
            TrainingCourseResource.file_content, TrainingCourseResource.withdrawn_at,
        ).where(TrainingCourseResource.id == item['id']))).one()
        assert (stored.created_by, stored.title, stored.filename) == (s.uid, title, filename)
        assert stored.file_content == original and stored.withdrawn_at is not None


@pytest.mark.asyncio
async def test_file_entitlement_follows_all_courses_in_enrolled_plan(learning):
    s = learning
    async with s.factory() as db:
        course = TrainingCourse(code='F'+uuid4().hex[:14], name='另一个培训课程', status='published')
        db.add(course)
        await db.commit()
        other = course.id
    try:
        path = f'/api/v1/training/courses/{other}/learning-resources/files'
        item = ok(await s.manager.post(path, data={'title': '补充资料'}, files={'file': ('extra.txt', b'extra')}))
        assert (await s.learner.get(item['url'])).status_code == 404
        assert item not in ok(await s.learner.get(s.own))['materials']
        async with s.factory() as db:
            db.add(TrainingPlanCourse(plan_id=s.plan, course_id=other))
            await db.commit()
        assert item in ok(await s.learner.get(s.own))['materials']
        assert (await s.learner.get(item['url'])).content == b'extra'
        async with s.factory() as db:
            await db.execute(delete(TrainingPlanCourse).where(TrainingPlanCourse.course_id == other))
            await db.commit()
        assert (await s.learner.get(item['url'])).status_code == 404
    finally:
        async with s.factory() as db:
            await db.execute(delete(TrainingCourse).where(TrainingCourse.id == other))
            await db.commit()
