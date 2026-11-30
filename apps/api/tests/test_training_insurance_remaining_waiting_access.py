"""培训和社保剩余写入口：真实登录、真实行锁或外键等待；仅服务器隔离库运行。"""
import asyncio
import json
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.system import Employee
from app.models.training import (
    ExamPaper, ExamQuestion, PlanExamPaper, TrainingCourse, TrainingEnrollment,
    TrainingPlan, TrainingPlanCourse,
)
from app.services.insurance import REQUIRED_KINDS
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer, wait_for_holder
from tests.test_training_publish_insurance_waiting_access import insurance_operator
from tests.rbac_client import patch_role


@pytest_asyncio.fixture
async def remaining_writer(training_writer):
    s = training_writer
    prefix = 'RW-' + uuid4().hex[:12]
    async with s.factory() as db:
        course = TrainingCourse(code=prefix, name='剩余权限合成课程', status='published')
        empty_course = TrainingCourse(code=prefix + '-E', name='可删除合成课程', status='draft')
        policies = [SiPolicy(code=prefix + suffix, name='剩余权限合成政策' + suffix,
            effective_from=date(2026, 1, 1), status='active') for suffix in ['-B', '-U']]
        db.add_all([course, empty_course, *policies])
        await db.flush()
        plans = [TrainingPlan(course_id=course.id, title='剩余权限合成计划' + str(i),
            training_date=date.today() + timedelta(days=30), capacity=20,
            status='draft' if i == 0 else 'published') for i in range(5)]
        question = ExamQuestion(course_id=course.id, question_type='true_false',
            stem='剩余权限合成题目', options=json.dumps(['正确', '错误'], ensure_ascii=False),
            answer='true', difficulty=1, status='active')
        db.add_all([*plans, question])
        await db.flush()
        papers = [ExamPaper(course_id=course.id, title='剩余权限合成试卷' + str(i),
            question_ids=json.dumps([question.id]), seed=0, source='manual') for i in range(2)]
        rates = [SiPolicyRate(policy_id=p.id, kind=kind, employee_rate=Decimal('.01'),
            employer_rate=Decimal('.01'), base_floor=Decimal('1000'), base_ceiling=Decimal('30000'))
            for p in policies for kind in REQUIRED_KINDS]
        db.add_all([*papers, *rates])
        await db.flush()
        db.add_all([
            TrainingEnrollment(plan_id=plans[2].id, employee_id=s.people[0], status='enrolled'),
            TrainingPlanCourse(plan_id=plans[3].id, course_id=course.id, sort_no=0),
            TrainingPlanCourse(plan_id=plans[4].id, course_id=course.id, sort_no=0),
            PlanExamPaper(plan_id=plans[4].id, paper_id=papers[0].id),
            EmployeeInsurance(employee_id=s.people[2], policy_id=policies[0].id,
                effective_from=date(2026, 1, 1), declared_base=Decimal('5000'), base_year=2026,
                status='active', remark='保留合成参保依据'),
        ])
        await db.commit()
        s.remaining_course = course.id
        s.remaining_empty_course = empty_course.id
        s.remaining_plans = [p.id for p in plans]
        s.remaining_question = question.id
        s.remaining_papers = [p.id for p in papers]
        s.remaining_policies = [p.id for p in policies]
        s.remaining_rate = next(r.id for r in rates if r.policy_id == policies[1].id and r.kind == 'pension')
        s.remaining_generation_candidates = set((await db.scalars(select(ExamQuestion.id).where(
            (ExamQuestion.course_id == course.id) | ExamQuestion.course_id.is_(None),
            ExamQuestion.status == 'active', ExamQuestion.question_type == 'true_false',
            ExamQuestion.difficulty == 1))).all())
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(EmployeeInsurance).where(EmployeeInsurance.policy_id.in_(s.remaining_policies)))
            await db.execute(delete(SiPolicyRate).where(SiPolicyRate.policy_id.in_(s.remaining_policies)))
            await db.execute(delete(SiPolicy).where(SiPolicy.id.in_(s.remaining_policies)))
            # 也包括通过正常接口新增的计划、题目、试卷；不碰父夹具原有资料。
            await db.execute(delete(TrainingPlan).where(TrainingPlan.course_id == s.remaining_course))
            await db.execute(delete(ExamPaper).where(ExamPaper.course_id == s.remaining_course))
            await db.execute(delete(ExamQuestion).where(ExamQuestion.course_id == s.remaining_course))
            await db.execute(delete(TrainingCourse).where(TrainingCourse.id.in_(
                [s.remaining_course, s.remaining_empty_course])))
            await db.commit()


async def remaining_state(s):
    """逐字段保留本夹具资料，不把明确收权引起的账号变化误算为业务修改。"""
    plans = select(TrainingPlan.id).where(TrainingPlan.course_id == s.remaining_course)
    criteria = [
        (TrainingCourse, TrainingCourse.id.in_([s.remaining_course, s.remaining_empty_course])),
        (TrainingPlan, TrainingPlan.course_id == s.remaining_course),
        (TrainingPlanCourse, TrainingPlanCourse.plan_id.in_(plans)),
        (TrainingEnrollment, TrainingEnrollment.plan_id.in_(plans)),
        (ExamQuestion, ExamQuestion.course_id == s.remaining_course),
        (ExamPaper, ExamPaper.course_id == s.remaining_course),
        (PlanExamPaper, PlanExamPaper.plan_id.in_(plans)),
        (SiPolicy, SiPolicy.id.in_(s.remaining_policies)),
        (SiPolicyRate, SiPolicyRate.policy_id.in_(s.remaining_policies)),
        (EmployeeInsurance, EmployeeInsurance.policy_id.in_(s.remaining_policies)),
        (Employee, Employee.id.in_(s.people)),
    ]
    async with s.factory() as db:
        result = {}
        for model, criterion in criteria:
            rows = (await db.scalars(select(model).where(criterion).order_by(model.id))).all()
            result[model.__tablename__] = {row.id: {
                c.name: deepcopy(getattr(row, c.name)) for c in model.__table__.columns
            } for row in rows}
        return result


OPERATIONS = [
    'course_archive', 'course_delete', 'plan_create', 'plan_publish', 'plan_cancel', 'plan_delete',
    'question_create', 'question_update', 'question_disable', 'paper_generate', 'paper_manual',
    'paper_update', 'plan_paper_create', 'insurance_policy_update', 'insurance_rate_update',
    'insurance_policy_delete', 'insurance_enrollment_create',
]


def operation_request(s, operation):
    """锁住请求确实要写的行，或新增记录必须引用的父记录；不是人为增加请求等待。"""
    course = s.remaining_course
    policy = s.remaining_policies[1]
    question = s.remaining_question
    paper = s.remaining_papers[0]
    draft, empty, busy, fresh, _ = s.remaining_plans
    training = '/api/v1/training'
    insurance = '/api/v1/insurance'
    specs = {
        'course_archive': (TrainingCourse, course, 'DELETE', f'{training}/courses/{course}', {}, 200),
        'course_delete': (TrainingCourse, s.remaining_empty_course, 'DELETE',
            f'{training}/courses/{s.remaining_empty_course}', {}, 200),
        'plan_create': (TrainingCourse, course, 'POST', f'{training}/plans', {
            'course_id': course, 'title': '正常新增合成计划', 'training_date': '2027-01-20', 'capacity': 20}, 201),
        'plan_publish': (TrainingPlan, draft, 'POST', f'{training}/plans/{draft}/publish', {}, 200),
        'plan_cancel': (TrainingPlan, busy, 'DELETE', f'{training}/plans/{busy}', {}, 200),
        'plan_delete': (TrainingPlan, empty, 'DELETE', f'{training}/plans/{empty}', {}, 200),
        'question_create': (TrainingCourse, course, 'POST', f'{training}/questions', {
            'course_id': course, 'question_type': 'true_false', 'stem': '正常新增合成题目',
            'answer': 'true', 'difficulty': 1}, 201),
        'question_update': (ExamQuestion, question, 'PUT', f'{training}/questions/{question}',
            {'stem': '正常修改合成题目'}, 200),
        'question_disable': (ExamQuestion, question, 'DELETE', f'{training}/questions/{question}', {}, 200),
        'paper_generate': (TrainingCourse, course, 'POST', f'{training}/papers/generate', {
            'course_id': course, 'title': '正常随机合成试卷', 'quotas': {'true_false': {'1': 1}}, 'seed': 1}, 201),
        'paper_manual': (TrainingCourse, course, 'POST', f'{training}/papers/manual', {
            'course_id': course, 'title': '正常手动合成试卷', 'question_ids': [question]}, 201),
        'paper_update': (ExamPaper, paper, 'PUT', f'{training}/papers/{paper}', {'title': '正常修改合成试卷'}, 200),
        'plan_paper_create': (TrainingPlan, fresh, 'PUT', f'{training}/plans/{fresh}/paper', {'paper_id': paper}, 200),
        'insurance_policy_update': (SiPolicy, policy, 'PUT', f'{insurance}/policies/{policy}',
            {'name': '正常修改合成政策'}, 200),
        'insurance_rate_update': (SiPolicyRate, s.remaining_rate, 'PUT', f'{insurance}/policies/{policy}',
            {'rates': [{'kind': 'pension', 'employee_rate': '0.02'}]}, 200),
        'insurance_policy_delete': (SiPolicy, policy, 'DELETE', f'{insurance}/policies/{policy}', {}, 200),
        'insurance_enrollment_create': (Employee, s.people[1], 'POST', f'{insurance}/enrollments', {
            'employee_id': s.people[1], 'policy_id': policy, 'effective_from': '2026-01-01',
            'declared_base': '5000', 'remark': '正常新增合成参保'}, 201),
    }
    return specs[operation]


def assert_normal_change(s, operation, payload, response, before, after):
    """正常对照不仅检查状态码，还核对实际保存和全部原资料。"""
    expected = deepcopy(before)
    direct = {
        'course_archive': ('training_course', s.remaining_course, 'status', 'archived'),
        'plan_publish': ('training_plan', s.remaining_plans[0], 'status', 'published'),
        'plan_cancel': ('training_plan', s.remaining_plans[2], 'status', 'cancelled'),
        'question_update': ('exam_question', s.remaining_question, 'stem', payload.get('stem')),
        'question_disable': ('exam_question', s.remaining_question, 'status', 'inactive'),
        'paper_update': ('exam_paper', s.remaining_papers[0], 'title', payload.get('title')),
        'insurance_policy_update': ('si_policy', s.remaining_policies[1], 'name', payload.get('name')),
        'insurance_rate_update': ('si_policy_rate', s.remaining_rate, 'employee_rate', Decimal('.02')),
    }
    if operation in direct:
        table, key, field, value = direct[operation]
        expected[table][key][field] = value
        expected[table][key]['updated_at'] = after[table][key]['updated_at']
    elif operation in ['course_delete', 'plan_delete', 'insurance_policy_delete']:
        table, key = {
            'course_delete': ('training_course', s.remaining_empty_course),
            'plan_delete': ('training_plan', s.remaining_plans[1]),
            'insurance_policy_delete': ('si_policy', s.remaining_policies[1]),
        }[operation]
        del expected[table][key]
        if operation == 'insurance_policy_delete':
            expected['si_policy_rate'] = {k: row for k, row in expected['si_policy_rate'].items()
                if row['policy_id'] != key}
    else:
        table, key = {
            'plan_create': ('training_plan', response.json().get('plan_id')),
            'question_create': ('exam_question', response.json().get('question_id')),
            'paper_generate': ('exam_paper', response.json().get('paper_id')),
            'paper_manual': ('exam_paper', response.json().get('paper_id')),
            'plan_paper_create': ('plan_exam_paper', None),
            'insurance_enrollment_create': ('employee_insurance', response.json().get('enrollment_id')),
        }[operation]
        added = set(after[table]) - set(before[table])
        assert len(added) == 1
        if key is None:
            key = next(iter(added))
        assert added == {key}
        row = after[table][key]
        if operation == 'plan_create':
            assert (row['course_id'], row['title'], row['training_date'], row['capacity'], row['status']) == (
                s.remaining_course, payload['title'], date(2027, 1, 20), 20, 'draft')
            links = set(after['training_plan_course']) - set(before['training_plan_course'])
            assert len(links) == 1
            link_id = next(iter(links))
            link = after['training_plan_course'][link_id]
            assert (link['plan_id'], link['course_id'], link['sort_no']) == (key, s.remaining_course, 0)
            expected['training_plan_course'][link_id] = link
        elif operation == 'question_create':
            assert (row['course_id'], row['stem'], row['question_type'], row['answer'], row['status']) == (
                s.remaining_course, payload['stem'], 'true_false', 'true', 'active')
            assert json.loads(row['options']) == ['正确', '错误']
        elif operation in ['paper_generate', 'paper_manual']:
            assert (row['course_id'], row['title'], row['source']) == (
                s.remaining_course, payload['title'], 'random' if operation == 'paper_generate' else 'manual')
            if operation == 'paper_generate':
                chosen = json.loads(row['question_ids'])
                assert len(chosen) == 1 and chosen[0] in s.remaining_generation_candidates
                assert chosen == response.json()['question_ids']
            else:
                assert json.loads(row['question_ids']) == [s.remaining_question]
            assert row['seed'] == (1 if operation == 'paper_generate' else 0)
        elif operation == 'plan_paper_create':
            assert (row['plan_id'], row['paper_id']) == (s.remaining_plans[3], s.remaining_papers[0])
        else:
            assert (row['employee_id'], row['policy_id'], row['effective_from'], row['declared_base'],
                row['base_year'], row['status'], row['remark']) == (
                s.people[1], s.remaining_policies[1], date(2026, 1, 1), Decimal('5000'), 2026,
                'active', payload['remark'])
        expected[table][key] = row
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize('change', ['none', 'permission'])
async def test_remaining_training_insurance_waiting_permission_change(remaining_writer, operation, change):
    s = remaining_writer
    insurance = operation.startswith('insurance_')
    actor = await insurance_operator(s) if insurance else s.worker
    model, key, method, path, payload, normal_status = operation_request(s, operation)
    before = await remaining_state(s)
    holder = s.factory()
    await holder.begin()
    await holder.execute(select(model.id).where(model.id == key).with_for_update())
    pid = await holder.scalar(text('SELECT pg_backend_pid()'))
    pending = asyncio.create_task(actor.request(method, path, json=payload))
    try:
        await wait_for_holder(s, pid, pending)
        if change == 'permission':
            revoked = await patch_role(s.admin, s.rid, dict(permission_codes=[
                'insurance:read' if insurance else 'training:read']))
            assert revoked.status_code == 200
    finally:
        await holder.rollback()
        await holder.close()
        response = await asyncio.wait_for(pending, 30)
    after = await remaining_state(s)
    print(json.dumps(dict(proof='REMAINING_TRAINING_INSURANCE_WAIT_ACCESS', operation=operation,
        change=change, status=response.status_code, original_records_unchanged=after == before)))
    assert response.status_code == (normal_status if change == 'none' else 401)
    if change == 'permission':
        assert after == before
    else:
        assert_normal_change(s, operation, payload, response, before, after)


@pytest.mark.asyncio
async def test_authorized_existing_plan_paper_replacement_is_persisted(remaining_writer):
    """独立业务对照：已授权换卷必须真正保存；不是等待收权反例。"""
    s = remaining_writer
    plan = s.remaining_plans[4]
    first = await s.worker.get(f'/api/v1/training/plans/{plan}/exam-paper')
    assert first.status_code == 200
    assert first.json()['paper_id'] == s.remaining_papers[0]
    before = await remaining_state(s)
    saved = await s.worker.put(f'/api/v1/training/plans/{plan}/paper', json={'paper_id': s.remaining_papers[1]})
    assert saved.status_code == 200
    assert saved.json()['paper_id'] == s.remaining_papers[1]
    reread = await s.worker.get(f'/api/v1/training/plans/{plan}/exam-paper')
    assert reread.status_code == 200
    after = await remaining_state(s)
    link_id = next(k for k, row in before['plan_exam_paper'].items() if row['plan_id'] == plan)
    print(json.dumps(dict(proof='AUTHORIZED_PLAN_PAPER_REPLACEMENT', status=saved.status_code,
        persisted_in_record=after['plan_exam_paper'][link_id]['paper_id'] == s.remaining_papers[1],
        persisted_in_readback=reread.json()['paper_id'] == s.remaining_papers[1])))
    assert reread.json()['paper_id'] == s.remaining_papers[1]
    expected = deepcopy(before)
    expected['plan_exam_paper'][link_id]['paper_id'] = s.remaining_papers[1]
    expected['plan_exam_paper'][link_id]['updated_at'] = after['plan_exam_paper'][link_id]['updated_at']
    assert after == expected
