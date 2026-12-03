"""在隔离服务器使用真实登录核对培训任务、课时和独立绩效事实。"""
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.system import Employee
from app.models.training import ExamPaper, PlanExamPaper, TrainingCourse, TrainingEnrollment, TrainingExamAttempt, TrainingPlan
from app.models.training_learning import (
    TrainingCertificate, TrainingCheckIn, TrainingCourseResource, TrainingLearningAssignment, TrainingLearningRecord,
)
from app.services.training_learning import business_date, training_learning_facts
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
            for table in (TrainingCertificate, TrainingCheckIn, TrainingLearningRecord):
                await db.execute(delete(table).where(table.assignment_id.in_(assignments)))
            await db.execute(delete(TrainingLearningAssignment).where(TrainingLearningAssignment.enrollment_id.in_(entries)))
            await db.execute(delete(TrainingCourseResource).where(TrainingCourseResource.course_id == s.course))
            await db.execute(delete(TrainingExamAttempt).where(TrainingExamAttempt.plan_id == s.plan))
            await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.id.in_(entries)))
            await db.execute(delete(PlanExamPaper).where(PlanExamPaper.plan_id == s.plan))
            await db.execute(delete(TrainingPlan).where(TrainingPlan.id == s.plan))
            await db.execute(delete(ExamPaper).where(ExamPaper.id == s.paper))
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
    assert ok(await s.learner.get('/api/v1/my/training/learning')) == []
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
