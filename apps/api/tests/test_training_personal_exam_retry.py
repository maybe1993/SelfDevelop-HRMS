"""员工补考、成绩展示和个人补考次数。"""
import pytest
from sqlalchemy import delete, select

from app.models.training import TrainingExamAttempt, TrainingExamRetry
from tests.test_employee_training_flow_real_get_matrix import (
    ROOT, accounts, good, no_answers, reader, training_read_sources, training_writer,
)


@pytest.mark.asyncio
async def test_personal_retry_and_frozen_results(training_read_sources):
    s = training_read_sources
    plan = s.rm_plans[0]
    exam = f'{ROOT}/my/training/catalog/{plan}/exam'
    entries = good(await s.admin.get(f'{ROOT}/training/plans/{plan}/enrollments'))
    other = next(e for e in entries if e['employee_id'] == s.people[2])
    entry = f"{ROOT}/training/enrollments/{other['enrollment_id']}"
    denied = await s.worker.post(exam + '/submit', json={'answers': {str(s.rm_question): 'false'}})
    assert denied.status_code >= 400
    assert good(await s.worker.get(exam))['attempts_used'] == 1
    good(await s.admin.put(f'{ROOT}/training/plans/{plan}', json={'passing_score': 80, 'show_question_results': True}))
    answer = {'answers': {str(s.rm_question): 'false'}}
    result = good(await s.rm_other.post(exam + '/submit', json=answer))
    assert result['passed'] is False and result['passing_score'] == 80
    assert result['question_results'] == [{'question_id': s.rm_question, 'correct': False}]
    no_answers(result)
    previous = good(await s.admin.get(entry + '/exam-history'))['attempts']
    assert len(previous) == 2 and previous[1]['passing_score'] == 60 and previous[1]['question_results'] is None
    extra = {'attempt_id': result['attempt_id'], 'reason': '本次培训安排一次补考'}
    try:
        viewer = await reader(s, ['training:read'], scope='self')
        assert (await viewer.get(entry + '/exam-history')).status_code in (403, 404)
        assert (await viewer.post(entry + '/exam-retry', json=extra)).status_code == 403
        good(await s.admin.post(entry + '/exam-retry', json=extra))
        good(await s.admin.post(entry + '/exam-retry', json=extra))
        reopened = good(await s.rm_other.get(exam))
        assert reopened['attempts_left'] == 1 and reopened['extra_attempts'] == 1
        passed = good(await s.rm_other.post(exam + '/submit', json={'answers': {str(s.rm_question): 'true'}}))
        assert passed['score'] == 100 and passed['passed'] is True
        history = good(await s.admin.get(entry + '/exam-history'))
        assert history['attempts'][1:] == previous
        assert history['exam_passed'] and history['attempts_left'] == 0
        assert (await s.admin.post(entry + '/exam-retry', json={**extra, 'attempt_id': passed['attempt_id']})).status_code == 409
    finally:
        async with s.factory() as db:
            await db.execute(delete(TrainingExamRetry).where(TrainingExamRetry.attempt_id.in_(
                select(TrainingExamAttempt.id).where(TrainingExamAttempt.plan_id == plan))))
            await db.commit()
