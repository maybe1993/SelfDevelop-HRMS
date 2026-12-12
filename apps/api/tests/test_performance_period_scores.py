"""实际登录、分数登记和培训事实合并。"""
import asyncio
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.api import performance
from app.models.hr import LifecycleEvent, TransferRecord
from app.models.system import Employee
from app.models.training import PlanExamPaper
from app.models.training_performance import PerformanceOtherScore, PerformancePeriod
from app.services.personnel_approval_effects import shanghai_today
from tests.rbac_client import patch_role
from tests.test_training_learning import accounts, learning, ok
from tests.test_training_write_access import login_role, training_writer  # noqa: F401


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


@pytest.mark.asyncio
async def test_performance_period_and_department_scores_follow_normal_roles(training_writer, monkeypatch):
    s = training_writer
    base = '/api/v1/performance/periods'
    today = date.today().isoformat()
    config = dict(name='岗位权限绩效' + uuid4().hex, start_date=today, end_date=today,
                  training=20, completion=50, exams=30, hours=20)
    rejected_config = {**config, 'name': config['name'] + '只读拒绝'}
    names = [config['name'], rejected_config['name']]
    async with s.factory() as db:
        numbers = dict((await db.execute(select(Employee.id, Employee.employee_no).where(
            Employee.id.in_(s.people)))).all())
    own, colleague, outside = (numbers[employee_id] for employee_id in s.people)
    sample = {'q': own[:-1]}

    async def sample_periods(client):
        return [row for row in ok(await client.get(base)) if row['name'] in names]

    async def independent_admin():
        observer, response = await s.login(is_admin=True)
        ok(response)
        return observer

    try:
        administrator = await login_role(s, ['performance:read', 'performance:configure'])
        assert ok(await administrator.get('/api/v1/auth/me'))['is_super'] is False
        created = ok(await administrator.post(base, json=config), 201)
        assert all(created[key] == config[key] for key in ('name', 'start_date', 'end_date'))
        assert all(Decimal(str(created[key])) == config[key] for key in ('training', 'completion', 'exams', 'hours'))
        period_id = created['id']
        results_url = f'{base}/{period_id}/results'
        scores_url = f'{base}/{period_id}/scores'
        assert ok(await s.admin.post(scores_url, json={'rows': [
            {'employee_no': outside, 'score': '78'},
        ]})) == {'saved': 1}
        before = ok(await s.admin.get(results_url, params=sample))
        assert before['total'] == 3
        initial = {row['employee_no']: row for row in before['items']}
        assert set(initial) == {own, colleague, outside}
        assert initial[colleague]['version'] == 0
        assert initial[outside]['version'] == 1 and Decimal(str(initial[outside]['other_score'])) == 78

        portal = await login_role(s, ['portal:access'], 'self')
        assert (await portal.get(results_url, params=sample)).status_code == 403
        reader = await login_role(s, ['performance:read'], 'dept')
        assert ok(await reader.get('/api/v1/auth/me'))['is_super'] is False
        assert await sample_periods(reader) == [created]
        assert ok(await reader.get(results_url, params=sample)) == {
            'total': 2, 'items': [initial[own], initial[colleague]],
        }
        assert ok(await reader.get(results_url, params={'q': outside})) == {'total': 0, 'items': []}
        assert (await reader.post(base, json=rejected_config)).status_code == 403
        assert await sample_periods(await independent_admin()) == [created]

        local_score = {'employee_no': colleague, 'score': '86'}
        assert (await reader.post(scores_url, json={'rows': [local_score]})).status_code == 403
        observer = await independent_admin()
        assert ok(await observer.get(results_url, params=sample)) == before

        scorer = await login_role(s, ['performance:read', 'performance:score'], 'dept')
        assert ok(await scorer.get('/api/v1/auth/me'))['is_super'] is False
        assert await sample_periods(scorer) == [created]
        employee_locks = []
        lock_employees = performance.lock_employees

        async def record_employee_locks(db, employee_ids, *, no_key=False):
            employee_locks.append(set(employee_ids))
            return await lock_employees(db, employee_ids, no_key=no_key)

        monkeypatch.setattr(performance, 'lock_employees', record_employee_locks)
        assert ok(await scorer.post(scores_url, json={'rows': [local_score]})) == {'saved': 1}
        assert employee_locks == [{s.people[0], s.people[1]}]
        [saved] = ok(await scorer.get(results_url, params={'q': colleague}))['items']
        assert saved['version'] == 1 and Decimal(str(saved['other_score'])) == 86
        assert ok(await scorer.get(results_url, params={'q': outside})) == {'total': 0, 'items': []}

        denied = await scorer.post(scores_url, json={'rows': [
            {**local_score, 'score': '90', 'expected_version': 1},
            {'employee_no': outside, 'score': '91', 'expected_version': 1},
        ]})
        assert denied.status_code == 404, denied.text
        observer = await independent_admin()
        assert ok(await observer.get(results_url, params=sample)) == {
            'total': 3, 'items': [initial[own], saved, initial[outside]],
        }
        async with s.factory() as db:
            assert (await db.get(PerformancePeriod, period_id)).actor_id == s.uid
            history = (await db.execute(select(
                PerformanceOtherScore.employee_id, PerformanceOtherScore.version,
                PerformanceOtherScore.score, PerformanceOtherScore.actor_id,
            ).where(PerformanceOtherScore.period_id == period_id))).all()
            assert set(history) == {
                (s.people[1], 1, Decimal('86'), s.uid),
                (s.people[2], 1, Decimal('78'), s.aid),
            }
    finally:
        async with s.factory.begin() as db:
            periods = select(PerformancePeriod.id).where(PerformancePeriod.name.in_(names))
            await db.execute(delete(PerformanceOtherScore).where(PerformanceOtherScore.period_id.in_(periods)))
            await db.execute(delete(PerformancePeriod).where(PerformancePeriod.name.in_(names)))


@pytest.mark.asyncio
async def test_department_score_entry_uses_current_department_after_transfer(training_writer):
    s = training_writer
    base = '/api/v1/performance/periods'
    today = shanghai_today().isoformat()
    case = '绩效负责人调动核对-' + uuid4().hex
    actor, colleague, outside = s.people
    async with s.factory() as db:
        numbers = dict((await db.execute(select(Employee.id, Employee.employee_no).where(
            Employee.id.in_(s.people)))).all())
    period = ok(await s.admin.post(base, json={
        'name': case, 'start_date': today, 'end_date': today, 'training': 20,
        'completion': 50, 'exams': 30, 'hours': 20,
    }), 201)['id']
    results = f'{base}/{period}/results'
    scores = f'{base}/{period}/scores'
    sample = {'q': numbers[actor][:-1]}
    first_score = {'employee_no': numbers[colleague], 'score': '86'}
    try:
        scorer = await login_role(s, ['performance:read', 'performance:score'], 'dept')
        assert ok(await scorer.post(scores, json={'rows': [first_score]})) == {'saved': 1}
        before = ok(await s.admin.get(results, params=sample))
        assert before['total'] == 3
        assert {item['employee_no'] for item in ok(await scorer.get(results, params=sample))['items']} == {
            numbers[actor], numbers[colleague],
        }
        ok(await s.admin.post(f'/api/v1/hr/employees/{actor}/lifecycle', json={
            'action': 'transfer', 'effective_date': today, 'department_id': s.departments[1], 'reason': case,
        }))
        assert {item['employee_no'] for item in ok(await scorer.get(results, params=sample))['items']} == {
            numbers[actor], numbers[outside],
        }
        refused = await scorer.post(scores, json={'rows': [{**first_score, 'score': '90', 'expected_version': 1}]})
        assert refused.status_code == 404, refused.text
        observer, response = await s.login(is_admin=True)
        ok(response)
        assert ok(await observer.get(results, params=sample)) == before
        assert ok(await scorer.post(scores, json={'rows': [
            {'employee_no': numbers[outside], 'score': '92'},
        ]})) == {'saved': 1}
        after = {row['employee_no']: row for row in ok(await observer.get(results, params=sample))['items']}
        assert after[numbers[colleague]] == next(row for row in before['items'] if row['employee_no'] == numbers[colleague])
        assert after[numbers[outside]]['version'] == 1
        assert Decimal(str(after[numbers[outside]]['other_score'])) == 92
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PerformanceOtherScore).where(PerformanceOtherScore.period_id == period))
            await db.execute(delete(PerformancePeriod).where(PerformancePeriod.id == period))
            for model in (LifecycleEvent, TransferRecord):
                await db.execute(delete(model).where(model.employee_id == actor, model.reason == case))


@pytest.mark.asyncio
async def test_department_score_save_waits_for_transfer_and_preserves_history(training_writer):
    s = training_writer
    base = '/api/v1/performance/periods'
    today = shanghai_today().isoformat()
    case = '绩效负责人调动并行核对-' + uuid4().hex
    actor, colleague, _ = s.people
    assert actor < colleague, '合成员工编号需保证先锁绩效负责人，再锁成绩所属员工'
    async with s.factory() as db:
        employee_no = await db.scalar(select(Employee.employee_no).where(Employee.id == colleague))
    period = ok(await s.admin.post(base, json={
        'name': case, 'start_date': today, 'end_date': today, 'training': 20,
        'completion': 50, 'exams': 30, 'hours': 20,
    }), 201)['id']
    scores = f'{base}/{period}/scores'
    results = f'{base}/{period}/results'
    search = {'q': employee_no}
    jobs = []

    async def score_history():
        async with s.factory() as db:
            return (await db.execute(select(PerformanceOtherScore.__table__)
                .where(PerformanceOtherScore.period_id == period).order_by(PerformanceOtherScore.id))).all()

    async def wait_for_employee_lock(task, lock_clause, *blockers):
        for _ in range(600):
            assert not task.done(), f'{lock_clause} 请求在观察到数据库等待前已结束'
            async with s.factory() as db:
                waiting = (await db.scalars(text(
                    "SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND lower(query) LIKE :statement "
                    "AND pg_blocking_pids(pid) && CAST(:blockers AS integer[])"
                ), {'statement': f'%from employee%{lock_clause}%', 'blockers': list(blockers)})).all()
            if waiting:
                assert len(waiting) == 1 and not task.done(), '须观察到指定请求的独立数据库连接'
                return waiting[0]
            await asyncio.sleep(.025)
        pytest.fail(f'未观察到 {lock_clause} 请求等待指定的员工行锁')

    try:
        scorer = await login_role(s, ['performance:read', 'performance:score'], 'dept')
        identity = ok(await scorer.get('/api/v1/auth/me'))
        assert identity['user_id'] == s.uid and not identity['is_super']
        original = {'employee_no': employee_no, 'score': '86'}
        assert ok(await scorer.post(scores, json={'rows': [original]})) == {'saved': 1}
        before = ok(await s.admin.get(results, params=search))
        [row] = before['items']
        assert row['version'] == 1 and Decimal(str(row['other_score'])) == 86
        history = await score_history()
        assert len(history) == 1

        async with s.factory() as transfer_gate, s.factory() as score_gate:
            await transfer_gate.execute(select(Employee.id).where(Employee.id == actor).with_for_update())
            transfer_gate_pid = await transfer_gate.scalar(text('SELECT pg_backend_pid()'))
            await score_gate.execute(select(Employee.id).where(Employee.id == colleague).with_for_update())
            score_gate_pid = await score_gate.scalar(text('SELECT pg_backend_pid()'))
            transfer = asyncio.create_task(s.admin.post(f'/api/v1/hr/employees/{actor}/lifecycle', json={
                'action': 'transfer', 'effective_date': today, 'department_id': s.departments[1], 'reason': case,
            }))
            jobs.append(transfer)
            transfer_pid = await wait_for_employee_lock(transfer, 'for update', transfer_gate_pid)

            submit = asyncio.create_task(scorer.post(scores, json={'rows': [
                {**original, 'score': '90', 'expected_version': 1},
            ]}))
            jobs.append(submit)
            submit_pid = await wait_for_employee_lock(submit, 'for no key update', transfer_gate_pid, transfer_pid)
            assert transfer_pid != submit_pid and not transfer.done()

            await transfer_gate.rollback()
            moved = ok(await asyncio.wait_for(transfer, 30))
            assert moved['employee_id'] == actor
            # 调动已完成时，成绩提交仍在同一连接等待目标员工的行锁。
            assert await wait_for_employee_lock(submit, 'for no key update', score_gate_pid) == submit_pid
            async with s.factory() as db:
                department = await db.scalar(select(Employee.department_id).where(Employee.id == actor))
                assert department == s.departments[1]
            await score_gate.rollback()

        refused = await asyncio.wait_for(submit, 30)
        assert refused.status_code == 404, refused.text
        assert ok(await scorer.get(results, params=search)) == {'total': 0, 'items': []}
        observer, response = await s.login(is_admin=True)
        ok(response)
        assert ok(await observer.get(results, params=search)) == before
        assert await score_history() == history
    finally:
        try:
            if jobs:
                await asyncio.wait_for(asyncio.gather(*jobs, return_exceptions=True), 30)
        finally:
            async with s.factory.begin() as db:
                await db.execute(delete(PerformanceOtherScore).where(PerformanceOtherScore.period_id == period))
                await db.execute(delete(PerformancePeriod).where(PerformancePeriod.id == period))
                for model in (LifecycleEvent, TransferRecord):
                    await db.execute(delete(model).where(model.employee_id == actor, model.reason == case))
