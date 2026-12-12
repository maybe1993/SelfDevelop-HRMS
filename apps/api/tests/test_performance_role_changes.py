"""用独立事务等待和重新登录核对绩效办理权限，仅用服务器演示库。"""
import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from app.models.system import Employee
from app.models.training_performance import PerformanceOtherScore, PerformancePeriod
from app.services.personnel_approval_effects import shanghai_today
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_learning import ok
from tests.test_training_write_access import login_role, training_writer, wait_for_holder  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['configure', 'score'])
@pytest.mark.parametrize('remove', [None, 'read', 'write'])
async def test_performance_permission_changed_while_saving(training_writer, action, remove):
    s = training_writer
    base = '/api/v1/performance/periods'
    name = '绩效保存期间权限核对-' + uuid4().hex
    day = shanghai_today()
    weights = dict(training=20, completion=50, exams=30, hours=20)
    config = dict(name=name, start_date=day.isoformat(), end_date=day.isoformat(), **weights)
    permissions = ['performance:read', f'performance:{action}']
    worker = await login_role(s, permissions)
    assert not ok(await worker.get('/api/v1/auth/me'))['is_super']
    period_ids = select(PerformancePeriod.id).where(PerformancePeriod.name == name)
    scoring = action == 'score'
    pending = None

    async def history():
        async with s.factory() as db:
            return (await db.execute(select(PerformanceOtherScore.__table__).where(
                PerformanceOtherScore.period_id.in_(period_ids)).order_by(PerformanceOtherScore.id))).all()

    try:
        path, payload = base, config
        if scoring:
            period = ok(await s.admin.post(base, json=config), 201)
            path = f"{base}/{period['id']}/scores"
            results = f"{base}/{period['id']}/results"
            async with s.factory() as db:
                numbers = dict((await db.execute(select(Employee.id, Employee.employee_no)
                    .where(Employee.id.in_(s.people)))).all())
            one, two, outside = (numbers[n] for n in s.people)
            search = {'q': one[:-1]}
            assert ok(await s.admin.post(path, json={'rows': [
                {'employee_no': one, 'score': '73'}, {'employee_no': outside, 'score': '84'},
            ]})) == {'saved': 2}
            before = ok(await s.admin.get(results, params=search))
            assert before['total'] == 3
            original = await history()
            assert len(original) == 2
            payload = {'rows': [
                {'employee_no': one, 'score': '92', 'expected_version': 1},
                {'employee_no': two, 'score': '81.5', 'expected_version': 0},
            ]}

        async with s.factory() as gate:
            if scoring:
                await gate.execute(select(Employee.id).where(Employee.id == s.people[1]).with_for_update())
            else:
                # 占用同名考核期，不占用稍后办理撤权的管理员账号。
                gate.add(PerformancePeriod(name=name, start_date=day, end_date=day, actor_id=s.uid, **weights))
                await gate.flush()
            pid = await gate.scalar(text('SELECT pg_backend_pid()'))
            pending = asyncio.create_task(worker.post(path, json=payload))
            try:
                await wait_for_holder(s, pid, pending)
                if remove:
                    keep = permissions[1:] if remove == 'read' else permissions[:1]
                    change_role = asyncio.create_task(patch_role(s.admin, s.rid, {'permission_codes': keep}))
                    done, _ = await asyncio.wait({change_role}, timeout=20)
                    if not done:
                        # 先释放本例制造的等待，再等请求自行退出，避免取消后事务仍占用连接。
                        await gate.rollback()
                        await change_role
                        pytest.fail('在释放本次占用前未能完成撤权')
                    ok(change_role.result())
                    assert not pending.done()
            finally:
                await gate.rollback()
        response = await asyncio.wait_for(pending, 30)
        if remove:
            assert response.status_code == 401
            assert (await worker.get(base)).status_code == 401
            fresh, login = await s.login()
            ok(login)
            assert (await fresh.get(base)).status_code == (403 if remove == 'read' else 200)
            assert (await fresh.post(path, json=payload)).status_code == 403
        else:
            saved = ok(response, 200 if scoring else 201)
        observer, login = await s.login(is_admin=True)
        ok(login)
        rows = [p for p in ok(await observer.get(base)) if p['name'] == name]
        after = await history()
        if not scoring:
            assert rows == ([] if remove else [saved])
            assert not after
            if not remove:
                assert all(saved[k] == config[k] for k in ('name', 'start_date', 'end_date'))
                assert all(Decimal(str(saved[k])) == v for k, v in weights.items())
        else:
            assert rows == [period]
            observed = ok(await observer.get(results, params=search))
            assert after[:2] == original
            if remove:
                assert after == original and observed == before
            else:
                assert saved == {'saved': 2} and len(after) == 4
                assert {(row.employee_id, row.version, row.score, row.actor_id) for row in after[2:]} == {
                    (s.people[0], 2, Decimal('92'), s.uid), (s.people[1], 1, Decimal('81.5'), s.uid)}
                assert {r['employee_no']: (r['version'], Decimal(str(r['other_score'])))
                        for r in observed['items']} == {
                    one: (2, Decimal('92')), two: (1, Decimal('81.5')), outside: (1, Decimal('84'))}
    finally:
        if pending is not None and not pending.done():
            await asyncio.gather(pending, return_exceptions=True)
        async with s.factory.begin() as db:
            await db.execute(delete(PerformanceOtherScore).where(PerformanceOtherScore.period_id.in_(period_ids)))
            await db.execute(delete(PerformancePeriod).where(PerformancePeriod.name == name))
