"""逐月核对的真实数据库准备；只用合成资料，不是API授权或公司工资验收。"""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError

from app.models.annual_opening_review import AnnualOpeningReview
from app.models.annual_payment import AnnualPaymentPlan
from app.models.legacy_payroll import (
    LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion,
)
from app.models.system import Employee
from app.services.annual_opening_native_sources import read_native_opening_wages
from app.services import annual_opening_review_store as store
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_annual_payroll_api import plan
from tests.test_annual_opening_native_sources import normal_lock, sources
from tests.test_legacy_payroll_sources import mapping, wage, payload


def opening(amount='150.00'):
    return dict(through_period='2026-11', paid_annual=amount, pending_deductions=[])


async def native_confirmation(s):
    async with s.factory() as db:
        value = await read_native_opening_wages(db, s.eid, 2026, '2026-11')
    return value['revision'], [dict(detail_id=row['detail_id'], expected_snapshot_digest=row['native_snapshot_digest'],
        item_ids=row['annual_item_candidate_ids'], no_annual_income=not row['annual_item_candidate_ids'],
        reason='逐份核对本系统原工资，普通收入不混作年度款', reference='合成原收入项目核对')
        for row in value['wages'] if row['can_select_for_opening']]


async def prepared(db, s, *, plan_id=None, actor_id=None):
    revision, confirmations = await native_confirmation(s)
    return await store.prepare_review_sources(db, plan_id=plan_id or s.pid, actor_id=actor_id or s.aid,
        expected_native_revision=revision, confirmations=confirmations, expected_external_references=s.external_refs)


async def append(db, s, *, key='first', previous=None, reason='核对两类原工资逐月来源后保存', plan_id=None, proof=None):
    proof = proof if proof is not None else await prepared(db, s, plan_id=plan_id)
    return await store.append_review(db, prepared=proof, plan_id=plan_id or s.pid, actor_id=s.aid,
        request_key=key, reason=reason, expected_previous_digest=previous)


async def rows(s):
    async with s.factory() as db:
        return list((await db.scalars(select(AnnualOpeningReview).where(
            AnnualOpeningReview.employee_id == s.eid).order_by(AnnualOpeningReview.id))).all())


@pytest_asyncio.fixture
async def opening_reviews(payroll_transactions):
    s = payroll_transactions
    s.lp_prefix = 'OR-' + uuid4().hex[:12]
    await normal_lock(s)
    link, _ = await mapping(s)
    original, _ = await wage(s, link)
    s.legacy_link, s.legacy_wage = link, original
    from app.services.legacy_payroll_sources import external_source_references
    async with s.factory() as db:
        s.external_refs = await external_source_references(db, s.eid, 2026, '2026-11')
    path = f'/api/v1/hr/employees/{s.eid}/salary-profiles'
    old = await s.a.get(path); assert old.status_code == 200
    response = await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile', json=dict(
        expected_configuration_token=old.json()['configuration_token'], effective_from='2026-01-01',
        monthly_salary=None, annual_salary='120000', annual_payout_mode='quarterly', monthly_payout_ratio='1'))
    assert response.status_code == 200
    s.pid = (await plan(s, opening=opening()))['id']
    async with s.factory() as db:
        person = Employee(employee_no=s.lp_prefix, name='核对计划归属的另一合成员工', status='active',
            hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
        db.add(person); await db.commit(); s.review_other = person.id
    try:
        yield s
    finally:
        async with s.factory() as db:
            ids = list((await db.scalars(select(AnnualOpeningReview.id).where(
                AnnualOpeningReview.employee_id == s.eid).order_by(AnnualOpeningReview.id.desc()))).all())
            for ident in ids:
                await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.id == ident))
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == s.eid))
            mappings = select(LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))
            wages = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(mappings))
            await db.execute(delete(LegacyPayrollWageVersion).where(LegacyPayrollWageVersion.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollWage).where(LegacyPayrollWage.mapping_id.in_(mappings)))
            await db.execute(delete(LegacyPayrollEmployeeVersion).where(LegacyPayrollEmployeeVersion.mapping_id.in_(mappings)))
            await db.execute(delete(LegacyPayrollEmployee).where(LegacyPayrollEmployee.id.in_(mappings)))
            await db.execute(delete(Employee).where(Employee.id == s.review_other))
            await db.commit()


@pytest.mark.asyncio
async def test_real_two_source_review_keeps_original_wages_tax_plans_and_retries_once(opening_reviews):
    s = opening_reviews; before = await sources(s)
    async with s.factory() as db:
        row, replay = await append(db, s)
        assert not replay and row.version == 1 and row.previous_id is row.previous_digest is None
        assert row.created_by == s.aid and row.plan_id == s.pid
        assert row.sources['normalized']['paid_annual'] == '150.00'
        assert [(m['period'], m['amount']) for m in row.sources['normalized']['months']] == [('2026-09', '150.00'), ('2026-11', '0.00')]
        assert len(row.sources['native_snapshots']) == len(row.sources['external_source_references']) == 1
        assert any(w['period'] == '2026-11' and w['no_annual_income'] is True for w in row.sources['normalized']['wages'])
        await db.commit(); ident, digest = row.id, row.digest
    async with s.factory() as db:
        repeated, replay = await append(db, s)
        assert replay and repeated.id == ident and repeated.digest == digest
        await db.commit()
    async with s.factory() as db:
        history = await store.review_history(db, s.eid, 2026)
        assert len(history) == 1
        assert await store.source_status(db, history[0]) == dict(history_valid=True, sources_current=True,
            native_current=True, external_current=True, status='CURRENT')
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_new_ratio_plan_same_economic_opening_keeps_original_chain_and_plan_records(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    newer = await plan(s, months=[dict(month=11, ratio='.25'), dict(month=12, ratio='.75')], opening=opening())
    before = await sources(s)
    async with s.factory() as db:
        second, replay = await append(db, s, key='ratio-plan', previous=first.digest, plan_id=newer['id'])
        assert not replay and second.version == 2 and second.previous_id == first.id
        assert second.opening_digest == first.opening_digest and second.plan_id != first.plan_id
        await db.commit()
    async with s.factory() as db:
        history = await store.review_history(db, s.eid, 2026)
        assert [row.id for row in history] == [first.id, second.id]
        assert history[0].sources == first.sources
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_changed_reason_same_request_or_stale_previous_cannot_append(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    for key, reason, previous, message in [
        ('first', '另一份核对说明', None, '请求编号'),
        ('new-request', '核对两类原工资逐月来源后保存', None, '逐月来源已由其他办理人更新，请重新读取后再核对'),
    ]:
        async with s.factory() as db:
            with pytest.raises(store.OpeningReviewStoreError, match=message):
                await append(db, s, key=key, reason=reason, previous=previous)
            await db.rollback()
    assert [row.id for row in await rows(s)] == [first.id]


@pytest.mark.asyncio
async def test_request_key_cannot_move_to_another_economic_opening_of_same_employee(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    await wage(s, s.legacy_link, data=payload('200.00', batch='corrected'), expected=s.legacy_wage.digest)
    from app.services.legacy_payroll_sources import external_source_references
    async with s.factory() as db:
        s.external_refs = await external_source_references(db, s.eid, 2026, '2026-11')
    another = (await plan(s, opening=opening('200.00')))['id']
    async with s.factory() as db:
        with pytest.raises(store.OpeningReviewStoreError, match='请求编号'):
            await append(db, s, plan_id=another)
        await db.rollback()
    assert [row.id for row in await rows(s)] == [first.id]


@pytest.mark.asyncio
async def test_legitimate_external_revision_keeps_old_signed_review_but_requires_fresh_source(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    original_packet = deepcopy(first.sources)
    await wage(s, s.legacy_link, data=payload(batch='new-reviewed-evidence'), expected=s.legacy_wage.digest)
    async with s.factory() as db:
        assert (await store.source_status(db, first)) == dict(history_valid=True, sources_current=False,
            native_current=True, external_current=False, status='NEEDS_REVIEW')
        await db.rollback()
    from app.services.legacy_payroll_sources import external_source_references
    async with s.factory() as db:
        s.external_refs = await external_source_references(db, s.eid, 2026, '2026-11')
    async with s.factory() as db:
        second, _ = await append(db, s, key='new-evidence', previous=first.digest)
        await db.commit()
    async with s.factory() as db:
        assert [r.id for r in await store.review_history(db, s.eid, 2026)] == [first.id, second.id]
        assert (await store.source_status(db, second))['sources_current'] is True
    assert (await rows(s))[0].sources == original_packet


@pytest.mark.asyncio
async def test_later_native_adjustment_marks_source_stale_without_rewriting_old_review(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    original_packet = deepcopy(first.sources)
    detail = original_packet['native_snapshots'][0]['detail_id']
    response = await s.a.post(f'/api/v1/payroll/details/{detail}/adjustments', json=dict(
        adjust_type='supplement', amount='20', reason='合成原工资后续独立调整'))
    assert response.status_code == 201
    async with s.factory() as db:
        status = await store.source_status(db, first)
        assert status['history_valid'] and not status['sources_current'] and not status['native_current']
    assert (await rows(s))[0].sources == original_packet


@pytest.mark.asyncio
async def test_internal_proof_is_not_a_client_dictionary_and_cannot_cross_transaction(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        for client_value in ({'status': 'CHECKED', 'confirmed': True}, None):
            with pytest.raises(store.OpeningReviewStoreError, match='来源须'):
                await append(db, s, proof=client_value or {'status': 'CHECKED'})
        proof = await prepared(db, s)
        async with s.factory() as other:
            with pytest.raises(store.OpeningReviewStoreError, match='本次事务'):
                await append(other, s, proof=proof)
        await db.rollback()
        with pytest.raises(store.OpeningReviewStoreError, match='本次事务'):
            await append(db, s, proof=proof)
    assert not await rows(s)


@pytest.mark.asyncio
async def test_caller_rollback_removes_only_uncommitted_review(opening_reviews):
    s = opening_reviews; before = await sources(s)
    async with s.factory() as db:
        row, _ = await append(db, s)
        assert row.id and await db.get(AnnualOpeningReview, row.id) is not None
        await db.rollback()
    assert not await rows(s) and await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['employee', 'year', 'request', 'version', 'previous_scope'])
async def test_sql_constraints_reject_cross_owner_or_duplicate_history(opening_reviews, change):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    values = store.review_values(first)
    values.pop('created_at')
    values.update(digest=first.digest, request_key='sql-another-request')
    if change == 'employee': values['employee_id'] = s.review_other
    elif change == 'year': values['year'] = 2027
    elif change == 'request': values.update(request_key='first', opening_digest='0' * 64)
    elif change == 'previous_scope':
        values.update(opening_digest='0' * 64, version=2, previous_id=first.id, previous_digest=first.digest)
    async with s.factory() as db:
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(AnnualOpeningReview(**values)); await db.flush()
        assert (await store.review_history(db, s.eid, 2026))[0].id == first.id
    assert len(await rows(s)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('target', ['review', 'plan', 'timestamp'])
async def test_changed_signed_history_is_refused_and_original_can_be_restored(opening_reviews, target):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    async with s.factory() as db:
        model, ident = (AnnualOpeningReview, first.id) if target != 'plan' else (AnnualPaymentPlan, s.pid)
        original = await db.get(model, ident)
        if target == 'review':
            old = deepcopy(original.sources); changed = deepcopy(old); changed['normalized']['months'][0]['amount'] = '151.00'
            column = model.sources
        elif target == 'timestamp':
            old = original.created_at; changed = old + timedelta(days=1); column = model.created_at
        else:
            old = deepcopy(original.month_ratios); changed = [dict(month=11, ratio='1')]; column = model.month_ratios
        await db.execute(update(model).where(model.id == ident).values({column: changed})); await db.commit()
    try:
        async with s.factory() as db:
            with pytest.raises(store.OpeningReviewStoreError, match='无法完整核对'):
                await store.review_history(db, s.eid, 2026)
    finally:
        async with s.factory() as db:
            await db.execute(update(model).where(model.id == ident).values({column: old})); await db.commit()
    async with s.factory() as db:
        assert len(await store.review_history(db, s.eid, 2026)) == 1


@pytest.mark.asyncio
async def test_two_real_connections_wait_for_source_gate_then_stale_writer_does_not_append(opening_reviews):
    s = opening_reviews
    holder = s.factory(); task = None
    try:
        first_proof = await prepared(holder, s)
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        waiter_pid = asyncio.Queue()
        async def second_writer():
            async with s.factory() as db:
                await waiter_pid.put(await db.scalar(text('SELECT pg_backend_pid()')))
                try:
                    await append(db, s, key='waiting-second')
                except store.OpeningReviewStoreError as exc:
                    await db.rollback()
                    return str(exc)
                raise AssertionError('旧前版不应保存第二份核对')
        task = asyncio.create_task(second_writer())
        pid = await asyncio.wait_for(waiter_pid.get(), 10)
        observed = False
        for _ in range(100):
            async with s.factory() as observer:
                observed = bool(await observer.scalar(text('SELECT :holder = ANY(pg_blocking_pids(:waiter)) '
                    'AND EXISTS (SELECT 1 FROM pg_locks WHERE pid=:waiter AND locktype=\'advisory\' AND NOT granted)'),
                    {'holder': holder_pid, 'waiter': pid}))
            if observed: break
            await asyncio.sleep(.05)
        assert observed and not task.done(), '必须观察同一来源闸持有者与等待者，客户端未提交不算等待'
        first, _ = await append(holder, s, proof=first_proof)
        await holder.commit()
        assert '其他办理人' in await asyncio.wait_for(task, 15)
        assert [row.id for row in await rows(s)] == [first.id]
    finally:
        await holder.rollback(); await holder.close()
        if task is not None and not task.done():
            # 已释放唯一已知持有事务后等待其自然结束；失败不称自动清理通过。
            await asyncio.wait_for(task, 15)


@pytest.mark.asyncio
async def test_sql_previous_row_can_have_only_one_successor(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    async with s.factory() as db:
        second, _ = await append(db, s, key='second', previous=first.digest); await db.commit()
    values = store.review_values(second)
    values.pop('created_at')
    values.update(version=3, request_key='fork', digest=second.digest)
    async with s.factory() as db:
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(AnnualOpeningReview(**values)); await db.flush()
        assert len(await store.review_history(db, s.eid, 2026)) == 2


@pytest.mark.asyncio
async def test_pure_history_and_source_status_do_not_take_exclusive_source_gate(opening_reviews):
    from app.services.legacy_payroll_sources import LOCK_KEY
    s = opening_reviews
    async with s.factory() as db:
        first, _ = await append(db, s); await db.commit()
    async with s.factory() as shared_holder:
        await shared_holder.execute(text('SELECT pg_advisory_xact_lock_shared(:key)'), {'key': LOCK_KEY})
        async def read_history():
            async with s.factory() as db:
                history = await store.review_history(db, s.eid, 2026)
                status = await store.source_status(db, history[0])
                return [row.id for row in history], status['sources_current']
        assert await asyncio.wait_for(read_history(), 10) == ([first.id], True)
        assert shared_holder.in_transaction()
        await shared_holder.rollback()


@pytest.mark.asyncio
async def test_added_zero_external_wage_invalidates_old_form_and_is_not_silently_omitted(opening_reviews):
    from app.services.legacy_payroll_sources import external_source_references, LegacyPayrollSourceChanged
    s = opening_reviews
    await wage(s, s.legacy_link, data=payload('0.00', period='2026-10'), wage_key='PAY-10', locator='第3行/另一份原工资')
    async with s.factory() as db:
        with pytest.raises(LegacyPayrollSourceChanged, match='已变化'):
            await prepared(db, s)
        await db.rollback()
    assert not await rows(s)
    async with s.factory() as db:
        s.external_refs = await external_source_references(db, s.eid, 2026, '2026-11')
    async with s.factory() as db:
        row, _ = await append(db, s)
        assert len(row.sources['external_source_references']) == 2
        assert [(month['period'], month['amount']) for month in row.sources['normalized']['months']] == [
            ('2026-09', '150.00'), ('2026-10', '0.00'), ('2026-11', '0.00')]
        await db.commit()


@pytest.mark.asyncio
async def test_proof_prepared_in_rolled_back_savepoint_cannot_reuse_released_locks(opening_reviews):
    s = opening_reviews
    async with s.factory() as db:
        checkpoint = await db.begin_nested()
        proof = await prepared(db, s)
        await checkpoint.rollback()
        with pytest.raises(store.OpeningReviewStoreError, match='本次事务'):
            await append(db, s, proof=proof)
        await db.rollback()
    assert not await rows(s)
