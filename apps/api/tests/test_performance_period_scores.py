"""实际登录、分数登记和培训事实合并。"""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.system import Employee
from app.models.training import PlanExamPaper
from app.models.training_performance import PerformanceOtherScore, PerformancePeriod
from tests.rbac_client import patch_role
from tests.test_training_learning import accounts, learning, ok


@pytest.mark.asyncio
async def test_results_follow_assignments_scope_and_atomic_score_batch(learning):
    s = learning
    base = '/api/v1/performance/periods'
    config = dict(name='演示绩效' + uuid4().hex[:6], start_date=s.today.isoformat(),
                  end_date=s.today.isoformat(), training=20, completion=50, exams=30, hours=20)
    assert (await s.learner.get(base)).status_code == 403
    assert (await s.manager.post(base, json={**config, 'hours': 21})).status_code == 422
    period = ok(await s.manager.post(base, json=config), 201)['id']
    try:
        path = f'{base}/{period}'
        async with s.factory() as db:
            own = (await db.get(Employee, s.employee)).employee_no
            peer = (await db.get(Employee, s.peer)).employee_no
        ok(await patch_role(s.manager, s.rid, dict(permission_codes=['performance:read', 'performance:score'],
                                                   data_scope_type='self')))
        scorer, response = await s.login()
        ok(response)
        assert (await scorer.post(base, json=config)).status_code == 403
        assert ok(await scorer.get(path + '/results', params={'q': peer}))['items'] == []
        score = {'employee_no': own, 'score': '85'}
        assert (await scorer.post(path + '/scores', json={'rows': [score, {'employee_no': peer, 'score': 20}]})).status_code == 404
        before = ok(await scorer.get(path + '/results'))['items']
        assert len(before) == 1 and before[0]['version'] == 0
        assert ok(await scorer.post(path + '/scores', json={'rows': [score]}))['saved'] == 1
        skipped = ok(await scorer.get(path + '/results'))['items'][0]
        assert skipped['status'] == 'excluded' and Decimal(str(skipped['overall_score'])) == 85
        assert (await scorer.post(path + '/scores', json={'rows': [score]})).status_code == 409
        # 这门演示课程只考核学习。分配任务时系统根据计划是否有试卷确定考试要求。
        async with s.factory() as db:
            await db.execute(delete(PlanExamPaper).where(PlanExamPaper.plan_id == s.plan))
            await db.commit()
        ok(await s.manager.put(s.managed, json={'target_minutes': 20, 'due_on': s.today.isoformat()}))
        assessed = ok(await scorer.get(path + '/results'))['items'][0]
        assert assessed['assigned'] == 1 and assessed['rates']['exams'] is None
        assert Decimal(str(assessed['overall_score'])) == 68
        ok(await scorer.post(path + '/scores', json={'rows': [{**score, 'expected_version': 1, 'score': '90'}]}))
        final = ok(await scorer.get(path + '/results'))['items'][0]
        assert Decimal(str(final['overall_score'])) == 72 and final['version'] == 2
        async with s.factory() as db:
            assert list(await db.scalars(select(PerformanceOtherScore.score).where(
                PerformanceOtherScore.period_id == period).order_by(PerformanceOtherScore.version))) == [85, 90]
    finally:
        async with s.factory() as db:
            await db.execute(delete(PerformanceOtherScore).where(PerformanceOtherScore.period_id == period))
            await db.execute(delete(PerformancePeriod).where(PerformancePeriod.id == period))
            await db.commit()
