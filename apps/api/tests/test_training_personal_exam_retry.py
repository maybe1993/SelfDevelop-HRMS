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
    own = next(e for e in entries if e['employee_id'] == s.people[0])
    own_entry = f"{ROOT}/training/enrollments/{own['enrollment_id']}"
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
    history_path = entry + '/exam-history'
    retry_path = entry + '/exam-retry'
    initial = good(await s.admin.get(history_path))
    previous = initial['attempts']
    assert len(previous) == 2 and previous[1]['passing_score'] == 60 and previous[1]['question_results'] is None
    assert initial['attempts_left'] == 0 and initial['extra_attempts'] == 0
    extra = {'attempt_id': result['attempt_id'], 'reason': '本次培训安排一次补考'}

    async def retry_records():
        async with s.factory() as db:
            query = select(TrainingExamRetry.actor_id, TrainingExamRetry.reason).where(
                TrainingExamRetry.attempt_id == extra['attempt_id'])
            return [tuple(row) for row in (await db.execute(query)).all()]

    async def read_history_independently():
        verifier, login = await s.login(is_admin=True)
        good(login)
        assert good(await verifier.get(ROOT + '/auth/me'))['user_id'] == s.aid
        return good(await verifier.get(history_path))

    try:
        personal_viewer = await reader(s, ['training:read'], scope='self')
        assert (await personal_viewer.get(history_path)).status_code in (403, 404)
        assert (await personal_viewer.post(retry_path, json=extra)).status_code == 403
        assert await read_history_independently() == initial

        viewer = await reader(s, ['training:read'], scope='dept')
        visible = good(await viewer.get(own_entry + '/exam-history'))
        assert visible['exam_passed'] and visible['attempts'][0]['score'] == 100
        assert (await viewer.get(history_path)).status_code == 404

        viewer = await reader(s, ['training:read'], scope='company')
        assert good(await viewer.get(history_path)) == initial
        assert (await viewer.post(retry_path, json=extra)).status_code == 403
        assert await read_history_independently() == initial
        assert await retry_records() == []

        permissions = ['training:read', 'training:write']
        department_writer = await reader(s, permissions, scope='dept')
        assert good(await department_writer.get(own_entry + '/exam-history')) == visible
        assert (await department_writer.get(history_path)).status_code == 404
        assert (await department_writer.post(retry_path, json=extra)).status_code == 404
        assert await read_history_independently() == initial
        assert await retry_records() == []

        company_writer = await reader(s, permissions, scope='company')
        assert good(await company_writer.get(history_path)) == initial
        good(await company_writer.post(retry_path, json=extra))
        good(await company_writer.post(retry_path, json=extra))
        registered = await read_history_independently()
        assert registered == {**initial, 'attempts_left': 1, 'extra_attempts': 1}
        assert await retry_records() == [(s.uid, extra['reason'])]
        reopened = good(await s.rm_other.get(exam))
        assert reopened['attempts_left'] == 1 and reopened['extra_attempts'] == 1
        passed = good(await s.rm_other.post(exam + '/submit', json={'answers': {str(s.rm_question): 'true'}}))
        assert passed['score'] == 100 and passed['passed'] is True
        history = await read_history_independently()
        assert history['attempts'][1:] == previous
        assert history['exam_passed'] and history['attempts_left'] == 0
        denied = await company_writer.post(retry_path, json={**extra, 'attempt_id': passed['attempt_id']})
        assert denied.status_code == 409, denied.text
        assert await read_history_independently() == history
        assert await retry_records() == [(s.uid, extra['reason'])]
    finally:
        async with s.factory() as db:
            await db.execute(delete(TrainingExamRetry).where(TrainingExamRetry.attempt_id.in_(
                select(TrainingExamAttempt.id).where(TrainingExamAttempt.plan_id == plan))))
            await db.commit()
