"""催办、重提、自报名及交卷：真实保存行/FK等待期间正常退出登录。"""
import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import re
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.approval import FlowInstance
from app.models.system import Employee, User
from app.models.training import (
    ExamPaper, ExamQuestion, PlanExamPaper, TrainingCourse, TrainingEnrollment,
    TrainingExamAttempt, TrainingPlan, TrainingPlanCourse,
)
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_request_contract import concurrent_requests  # noqa: F401
from tests.test_portal_leave_waiting_sessions import (
    source_state as leave_state, assert_same_source, request_body, submit_pending, approve,
    add_target_rows, changed_fields,
)


TRAINING_MODELS = (TrainingCourse, TrainingPlan, TrainingPlanCourse, TrainingEnrollment,
                   ExamQuestion, ExamPaper, PlanExamPaper, TrainingExamAttempt)


async def source_state(s):
    state = await leave_state(s)
    async with s.factory() as db:
        for model in TRAINING_MODELS:
            table = model.__table__
            state[table.name] = {
                tuple(row[column.name] for column in table.primary_key.columns): deepcopy(dict(row))
                for row in (await db.execute(select(table))).mappings()}
    return state


@pytest_asyncio.fixture
async def portal_remaining_writer(concurrent_requests):
    s = concurrent_requests
    s.p4_admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    changed = await patch_role(s.p4_admin, s.rid, dict(permission_codes=['portal:access'], data_scope_type='self'))
    assert changed.status_code == 200
    s.p4_worker, response = await s.login()
    assert response.status_code == 200
    me = await s.p4_worker.get('/api/v1/auth/me')
    assert me.status_code == 200 and not me.json()['is_super']
    assert set(me.json()['permissions']) == {'portal:access'}
    s.p4_employee = me.json()['employee_id']
    assert s.p4_employee is not None
    s.p4_course = s.p4_other = s.p4_paper = s.p4_question = None
    s.p4_plans = []
    try:
        # 原请假及其可信生效依据由正常申请和最终批准形成，不直接写审批状态。
        original, node = await submit_pending(s, s.p4_worker, request_body('2026-11-02', '保留的原请假资料'))
        await approve(s, s.p4_admin, original, node)
        s.p4_instance, s.p4_node = await submit_pending(
            s, s.p4_worker, request_body('2026-11-04', '员工催办重提的原申请'))
        prefix = 'P4-' + uuid4().hex[:12]
        async with s.factory() as db:
            course = TrainingCourse(code=prefix, name='员工等待检查课程', status='published')
            other = Employee(employee_no=prefix + '-KEEP', name='保留原培训成绩的另一员工',
                status='active', hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
            db.add_all([course, other])
            await db.flush()
            s.p4_course, s.p4_other = course.id, other.id
            plans = [TrainingPlan(course_id=course.id, title=title, capacity=20,
                training_date=date.today() + timedelta(days=30), status='published', max_exam_attempts=3)
                for title in ('可自主报名的合成计划', '可再次交卷的合成计划')]
            question = ExamQuestion(course_id=course.id, question_type='true_false',
                stem='合成判断题', options=json.dumps(['正确', '错误'], ensure_ascii=False), answer='true')
            db.add_all([*plans, question])
            await db.flush()
            s.p4_plans, s.p4_question = [plan.id for plan in plans], question.id
            paper = ExamPaper(course_id=course.id, title='员工等待检查试卷',
                question_ids=json.dumps([question.id]), seed=1, source='manual')
            db.add(paper)
            await db.flush()
            s.p4_paper = paper.id
            db.add(PlanExamPaper(plan_id=plans[1].id, paper_id=paper.id))
            await db.commit()
        # 他人的原报名和13分由正常管理入口形成，本人的旧0分由正常交卷形成。
        for plan in s.p4_plans:
            enrolled = await s.p4_admin.post(f'/api/v1/training/plans/{plan}/enroll',
                params={'employee_id': s.p4_other}, json={})
            assert enrolled.status_code == 201
            graded = await s.p4_admin.post(f"/api/v1/training/enrollments/{enrolled.json()['enrollment_id']}/record",
                params={'status': 'completed', 'score': 13}, json={})
            assert graded.status_code == 200
        own = await s.p4_worker.post(f'/api/v1/my/training/catalog/{s.p4_plans[1]}/self-enroll', json={})
        assert own.status_code == 201
        s.p4_own_entry = own.json()['enrollment_id']
        first = await s.p4_worker.post(f'/api/v1/my/training/catalog/{s.p4_plans[1]}/exam/submit',
            json={'answers': {str(s.p4_question): 'false'}, 'duration_seconds': 10})
        assert first.status_code == 200 and first.json()['score'] == 0
        s.p4_old_attempt = first.json()['attempt_id']
        exam = await s.p4_worker.get(f'/api/v1/my/training/catalog/{s.p4_plans[1]}/exam')
        assert exam.status_code == 200
        assert exam.json()['attempts_used'] == 1 and exam.json()['attempts_left'] == 2
        assert exam.json()['last_attempt']['score'] == 0
        assert all('answer' not in row for row in exam.json()['questions'])
        yield s
    finally:
        async with s.factory() as db:
            if s.p4_plans:
                for model in (TrainingExamAttempt, PlanExamPaper, TrainingEnrollment, TrainingPlanCourse):
                    await db.execute(delete(model).where(model.plan_id.in_(s.p4_plans)))
                await db.execute(delete(TrainingPlan).where(TrainingPlan.id.in_(s.p4_plans)))
            if s.p4_paper is not None:
                await db.execute(delete(ExamPaper).where(ExamPaper.id == s.p4_paper))
            if s.p4_question is not None:
                await db.execute(delete(ExamQuestion).where(ExamQuestion.id == s.p4_question))
            if s.p4_course is not None:
                await db.execute(delete(TrainingCourse).where(TrainingCourse.id == s.p4_course))
            if s.p4_other is not None:
                await db.execute(delete(Employee).where(Employee.id == s.p4_other))
            await db.commit()


async def prepare_operation(s, operation):
    if operation == 'resubmit':
        rejected = await s.p4_admin.post(f'/api/v1/my/todo/{s.p4_node}/act', json={'action': 'reject'})
        assert rejected.status_code == 200 and rejected.json()['status'] == 'rejected'
        async with s.factory() as db:
            instance = await db.get(FlowInstance, s.p4_instance)
            assert instance.action_count == 1 and instance.reject_strategy == 'to_previous'
    if operation == 'urge':
        return f'/api/v1/my/requests/{s.p4_instance}/urge', {'comment': '本人正常催办核对'}
    if operation == 'resubmit':
        return f'/api/v1/my/requests/{s.p4_instance}/resubmit', {'detail': {}}
    if operation == 'self_enroll':
        return f'/api/v1/my/training/catalog/{s.p4_plans[0]}/self-enroll', {}
    assert operation == 'exam_submit'
    return f'/api/v1/my/training/catalog/{s.p4_plans[1]}/exam/submit', {
        'answers': {str(s.p4_question): 'true'}, 'duration_seconds': 42}


async def take_holder(s, holder, operation):
    if operation in ('urge', 'resubmit'):
        model, identifier = FlowInstance, s.p4_instance
    elif operation == 'self_enroll':
        model, identifier = TrainingPlan, s.p4_plans[0]
    else:
        model, identifier = TrainingEnrollment, s.p4_own_entry
    await holder.execute(select(model.id).where(model.id == identifier).with_for_update())


async def observe_save_wait(s, holder_pid, pending, operation, requester=None):
    # 明确区分日志INSERT外键、原申请行、报名计划取锁/旧版INSERT外键、成绩UPDATE行。
    patterns = {
        'urge': r'\binsert\s+into\s+"?flow_action_log"?\b',
        'resubmit': r'\bfrom\s+"?flow_instance"?\b',
        'self_enroll': r'\b(?:insert\s+into\s+"?training_enrollment"?|from\s+"?training_plan"?)\b',
        'exam_submit': r'\bupdate\s+"?training_enrollment"?\b',
    }
    for _ in range(600):
        async with s.factory() as db:
            rows = (await db.execute(text(
                "SELECT pid, query, wait_event FROM pg_stat_activity "
                "WHERE datname=current_database() AND wait_event_type='Lock' "
                "AND :holder=ANY(pg_blocking_pids(pid))"
            ), {'holder': holder_pid})).mappings().all()
        for row in rows:
            query = row['query'].lower()
            if (re.search(patterns[operation], query) and row['wait_event'] != 'advisory'
                    and (operation != 'resubmit' or 'for update' in query)
                    and (operation != 'self_enroll' or 'for update' in query
                         or re.search(r'\binsert\s+into\s+"?training_enrollment"?\b', query))
                    and (requester is None or row['pid'] == requester)):
                assert not pending.done(), '原请求已结束，不能当作保存等待'
                return row['pid']
        if pending.done():
            raise AssertionError('请求没有等待指定业务保存位置，不能替代真实在途基线')
        await asyncio.sleep(.025)
    raise AssertionError('未取得指定连接阻塞本次保存行/FK的真实数据库证据')


def normal_changes(s, operation, response, before, after):
    expected = deepcopy(before)
    if operation in ('urge', 'resubmit'):
        logs = add_target_rows(expected, before, after, 'flow_action_log',
            lambda row: row['instance_id'] == s.p4_instance, 1)
        log = logs[0]
        assert log['action'] == operation and log['actor_id'] == s.uid
        assert log['node_instance_id'] is None and log['template_version_id'] is None
        if operation == 'urge':
            assert log['comment'] == '本人正常催办核对' and log['form_snapshot'] == {}
            assert log['node_key'] == before['flow_instance'][(s.p4_instance,)]['current_node_key']
        else:
            instance = after['flow_instance'][(s.p4_instance,)]
            assert instance['status'] == 'pending' and instance['action_count'] == 2
            assert instance['finished_at'] is None
            assert log['comment'] == '重新提交' and log['form_snapshot'] == {'status_after': 'pending'}
            changed_fields(expected, after, 'flow_instance', (s.p4_instance,),
                ['status', 'action_count', 'finished_at', 'updated_at'])
            nodes = add_target_rows(expected, before, after, 'flow_node_instance',
                lambda row: row['instance_id'] == s.p4_instance, 1)
            assert nodes[0]['status'] == 'pending' and nodes[0]['assignee_id'] == s.aid
            assert nodes[0]['dedup_key'] == f'{s.p4_instance}:review:{s.aid}:re:2'
            assert nodes[0]['approved_count'] == nodes[0]['rejected_count'] == 0
            key = next(key for key, row in before['leave_usage'].items() if row['instance_id'] == s.p4_instance)
            assert before['leave_usage'][key]['state'] == 'released'
            assert after['leave_usage'][key]['state'] == 'reserved'
            changed_fields(expected, after, 'leave_usage', key, ['state', 'updated_at'])
    elif operation == 'self_enroll':
        entries = add_target_rows(expected, before, after, 'training_enrollment',
            lambda row: row['plan_id'] == s.p4_plans[0] and row['employee_id'] == s.p4_employee, 1)
        row = entries[0]
        assert row == dict(id=response.json()['enrollment_id'], plan_id=s.p4_plans[0],
            employee_id=s.p4_employee, status='enrolled', score=None,
            created_at=row['created_at'], updated_at=row['updated_at'])
    else:
        attempts = add_target_rows(expected, before, after, 'training_exam_attempt',
            lambda row: row['plan_id'] == s.p4_plans[1] and row['employee_id'] == s.p4_employee, 1)
        row = attempts[0]
        assert row == dict(id=response.json()['attempt_id'], plan_id=s.p4_plans[1],
            paper_id=s.p4_paper, employee_id=s.p4_employee,
            answers=json.dumps({str(s.p4_question): 'true'}, ensure_ascii=False),
            score=100, total_questions=1, correct_count=1, duration_seconds=42,
            passing_score=60, question_results=None,
            submitted_at=row['submitted_at'], created_at=row['created_at'], updated_at=row['updated_at'])
        assert row['submitted_at'] is not None
        assert after['training_enrollment'][(s.p4_own_entry,)]['score'] == 100
        changed_fields(expected, after, 'training_enrollment', (s.p4_own_entry,), ['score', 'updated_at'])
        assert response.json()['score'] == 100 and response.json()['correct_count'] == response.json()['total_questions'] == 1
    assert_same_source(after, expected)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', [
    pytest.param('urge', 'none', id='urge-none'),
    pytest.param('urge', 'logout', id='urge-logout'),
    pytest.param('resubmit', 'none', id='resubmit-none'),
    pytest.param('resubmit', 'logout', id='resubmit-logout'),
    pytest.param('self_enroll', 'none', id='self-enroll-none'),
    pytest.param('self_enroll', 'logout', id='self-enroll-logout'),
    pytest.param('exam_submit', 'none', id='exam-submit-none'),
    pytest.param('exam_submit', 'logout', id='exam-submit-logout'),
])
async def test_portal_remaining_rechecks_session_after_real_save_wait(portal_remaining_writer, operation, change):
    s = portal_remaining_writer
    path, payload = await prepare_operation(s, operation)
    before = await source_state(s)
    assert before['training_exam_attempt'][(s.p4_old_attempt,)]['score'] == 0
    assert before['training_enrollment'][(s.p4_own_entry,)]['score'] == 0
    sid = s.p4_worker.cookies.get('session_id')
    assert sid and await s.redis.exists('session:' + sid)
    probe = s.client()
    probe.cookies.set('session_id', sid)
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        await take_holder(s, holder, operation)
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.p4_worker.post(path, json=payload))
        invalidated = False
        try:
            requester_pid = await observe_save_wait(s, holder_pid, pending, operation)
            if change == 'logout':
                exited = await asyncio.wait_for(s.p4_worker.post('/api/v1/auth/logout'), 15)
                assert exited.status_code == 200
            cookie_status = (await probe.get('/api/v1/auth/me')).status_code
            assert cookie_status == (401 if change == 'logout' else 200)
            if change == 'logout':
                invalidated = not await s.redis.exists('session:' + sid)
                assert invalidated
            assert_same_source(await source_state(s), before)
            await observe_save_wait(s, holder_pid, pending, operation, requester_pid)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await source_state(s)
        expected_status = 401 if change == 'logout' else 201 if operation == 'self_enroll' else 200
        print(json.dumps(dict(proof='PORTAL_REMAINING_SAVE_WAIT_LOGOUT', operation=operation, change=change,
            stage={'urge': 'action_log_insert_fk', 'resubmit': 'original_request_for_update',
                   'self_enroll': 'plan_for_update_or_enrollment_insert_fk', 'exam_submit': 'enrollment_score_update'}[operation],
            holder_pid=holder_pid, requester_pid=requester_pid, actual_save_wait=True,
            same_request_waited_after_action=True, original_cookie_status_before_release=cookie_status,
            original_cookie_invalidated_before_release=invalidated,
            status=response.status_code, expected_status=expected_status,
            all_sources_unchanged=after == before, business_changed=after != before)))
        assert response.status_code == expected_status
        if change == 'logout':
            assert_same_source(after, before)
        else:
            normal_changes(s, operation, response, before, after)
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            try:
                await asyncio.wait_for(asyncio.shield(pending), 30)
            except Exception:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
