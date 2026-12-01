"""候选回归：无课程题目、改课程引用、已有挂接换卷，真实登录且不模拟认证。"""
import asyncio
import json
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.system import User
from app.models.training import ExamPaper, ExamQuestion, TrainingCourse
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer, wait_for_holder
from tests.test_training_insurance_remaining_waiting_access import remaining_writer, remaining_state
from tests.rbac_client import patch_role


async def parameter_state(s, stem):
    state = await remaining_state(s)
    async with s.factory() as db:
        # 改课程后不能因原查询只看旧课程而漏掉该题；也显式纳入本次新增的全局题目。
        rows = (await db.scalars(select(ExamQuestion).where(
            (ExamQuestion.id == s.remaining_question) | (ExamQuestion.stem == stem)))).all()
        for row in rows:
            state['exam_question'][row.id] = {
                column.name: deepcopy(getattr(row, column.name)) for column in ExamQuestion.__table__.columns}
    return state


async def blocked_pids(s, holder_pid, prior_pid):
    async with s.factory() as db:
        return set((await db.scalars(text(
            "SELECT pid FROM pg_stat_activity WHERE datname=current_database() "
            "AND wait_event_type='Lock' AND "
            "(:holder=ANY(pg_blocking_pids(pid)) OR :prior=ANY(pg_blocking_pids(pid)))"
        ), {'holder': holder_pid, 'prior': prior_pid})).all())


async def wait_for_additional_waiter(s, holder_pid, first_pid, pending):
    """不能把已排队的管理员请求误当作题目请求已到最终复核；必须看到第二个连接。"""
    for _ in range(600):
        pids = await blocked_pids(s, holder_pid, first_pid)
        if pids - {first_pid}:
            assert not pending.done()
            return
        await asyncio.sleep(.025)
    raise AssertionError('题目请求未实际进入登录复核等待，不能以先前管理员等待替代')


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['question_no_course', 'question_change_course', 'existing_plan_change_paper'])
@pytest.mark.parametrize('change', ['none', 'permission'])
async def test_training_parameter_writes_recheck_after_actual_wait(remaining_writer, operation, change):
    s = remaining_writer
    stem = '无课程合成题目-' + uuid4().hex[:16]
    if operation == 'question_no_course':
        model, key = User, s.uid
        method, path, normal_status = 'POST', '/api/v1/training/questions', 201
        payload = {'question_type': 'true_false', 'stem': stem, 'answer': 'true', 'difficulty': 1}
    elif operation == 'question_change_course':
        model, key = TrainingCourse, s.remaining_empty_course
        method, path, normal_status = 'PUT', f'/api/v1/training/questions/{s.remaining_question}', 200
        payload = {'course_id': key}
    else:
        model, key = ExamPaper, s.remaining_papers[1]
        method, path, normal_status = 'PUT', f'/api/v1/training/plans/{s.remaining_plans[4]}/paper', 200
        payload = {'paper_id': key}
    before = await parameter_state(s, stem)
    holder = s.factory()
    revoke = pending = None
    try:
        await holder.begin()
        await holder.execute(select(model.id).where(model.id == key).with_for_update())
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        if operation == 'question_no_course' and change == 'permission':
            # 无业务外键可锁。让正常撤权先排队，题目在真正的最终登录复核处随后排队。
            revoke = asyncio.create_task(patch_role(s.admin, s.rid, dict(permission_codes=['training:read'])))
            await wait_for_holder(s, pid, revoke)
            first_pids = await blocked_pids(s, pid, pid)
            assert len(first_pids) == 1
            first_pid = next(iter(first_pids))
        pending = asyncio.create_task(s.worker.request(method, path, json=payload))
        try:
            if operation == 'question_no_course' and change == 'permission':
                await wait_for_additional_waiter(s, pid, first_pid, pending)
            else:
                await wait_for_holder(s, pid, pending)
                if change == 'permission':
                    revoked = await patch_role(s.admin, s.rid, dict(permission_codes=['training:read']))
                    assert revoked.status_code == 200
        finally:
            await holder.rollback()
            await holder.close()
        if revoke is not None:
            revoked = await asyncio.wait_for(revoke, 30)
            assert revoked.status_code == 200
        response = await asyncio.wait_for(pending, 30)
        after = await parameter_state(s, stem)
        print(json.dumps(dict(proof='TRAINING_PARAMETER_WAIT_ACCESS', operation=operation, change=change,
            wait_kind='final_login' if operation == 'question_no_course' else 'new_foreign_key',
            status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'permission':
            assert after == before
        else:
            expected = deepcopy(before)
            if operation == 'question_no_course':
                added = set(after['exam_question']) - set(before['exam_question'])
                assert added == {response.json()['question_id']}
                new_id = next(iter(added))
                question = after['exam_question'][new_id]
                assert (question['course_id'], question['stem'], question['question_type'], question['answer'],
                    question['difficulty'], question['status']) == (None, stem, 'true_false', 'true', 1, 'active')
                assert json.loads(question['options']) == ['正确', '错误']
                expected['exam_question'][new_id] = question
            elif operation == 'question_change_course':
                table, row_id, field, value = 'exam_question', s.remaining_question, 'course_id', key
                expected[table][row_id][field] = value
                expected[table][row_id]['updated_at'] = after[table][row_id]['updated_at']
            else:
                table = 'plan_exam_paper'
                row_id = next(k for k, row in before[table].items() if row['plan_id'] == s.remaining_plans[4])
                expected[table][row_id]['paper_id'] = key
                expected[table][row_id]['updated_at'] = after[table][row_id]['updated_at']
                readback = await s.worker.get(f'/api/v1/training/plans/{s.remaining_plans[4]}/exam-paper')
                assert readback.status_code == 200 and readback.json()['paper_id'] == key
            assert after == expected
    finally:
        await holder.rollback()
        await holder.close()
        for task in [revoke, pending]:
            if task is not None:
                try:
                    await asyncio.wait_for(task, 30)
                except Exception:
                    pass
        # 无所属课程题目不依赖课程级联，必须明确清理本用例的唯一合成题干。
        async with s.factory() as db:
            await db.execute(delete(ExamQuestion).where(ExamQuestion.stem == stem))
            await db.commit()
