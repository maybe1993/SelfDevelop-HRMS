"""跨年工资试算和逐人重开竞争，使用真实登录和服务器隔离库。"""

import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import Request
from sqlalchemy import delete, select, text

from app.api.auth import ApiError
from app.api.deps import get_current_principal
from app.models.attendance import PunchRecord, ShiftSchedule
from app.models.payroll import PayrollDetail, PayrollMonthStart, PayrollTask, TaxLedger
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee
from app.services import payroll_month_start
from app.services.payroll_reopen import register_payroll_reopen_revision
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401


@pytest_asyncio.fixture
async def adjacent_payroll(payroll_transactions):
    sample = payroll_transactions
    employee_no = 'PENDING-' + uuid4().hex[:12]
    async with sample.factory.begin() as db:
        other = Employee(employee_no=employee_no, name='重开保护合成员工', status='active',
                         hire_date=datetime(2026, 11, 1, tzinfo=timezone.utc))
        previous = PayrollTask(scheme_id=sample.schemes[0], period='2026-12', status='locked',
                               idempotency_key=uuid4().hex)
        db.add_all([other, previous])
        await db.flush()
        other_id, previous_id = other.id, previous.id
        for employee_id in (sample.eid, other_id):
            db.add(PayrollDetail(task_id=previous_id, employee_id=employee_id, period=previous.period,
                                 status='locked', gross_pay=Decimal('2000'), net_pay=Decimal('1800'),
                                 tax=Decimal('200')))
            db.add(TaxLedger(employee_id=employee_id, tax_year=2026, cumulative_income=Decimal('2000'),
                             cumulative_tax_paid=Decimal('200'), months_paid=12))
        shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == sample.eid,
        ).limit(1))
        for offset in range(31):
            day = date(2027, 1, 1) + timedelta(days=offset)
            db.add(ShiftSchedule(employee_id=sample.eid, work_date=day, shift_id=shift_id))
            db.add_all(PunchRecord(
                employee_id=sample.eid, work_date=day, punch_type=side, punch_minute=minute,
                source_system='csv', external_id=f'reopen-{sample.eid}-{day}-{side}', content_hash='a'*64,
            ) for side, minute in [('punch_in', 540), ('punch_out', 1080)])
        source = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == sample.eid))
        db.add(PayrollTaxInput(
            employee_id=sample.eid, period='2027-01', policy_id=source.policy_id, version=1,
            created_by=sample.aid, reason='隔离测试新年期初', parameters=deepcopy(source.parameters),
        ))
    try:
        refreshed = await sample.a.post('/api/v1/attendance/calculate', json={
            'start_date': '2027-01-01', 'end_date': '2027-01-31', 'employee_ids': [sample.eid],
        })
        assert refreshed.status_code == 200, refreshed.text
        yield sample, other_id, employee_no, previous_id
    finally:
        async with sample.factory.begin() as db:
            originals = select(PayrollDetail.id).where(PayrollDetail.task_id == previous_id)
            await db.execute(delete(PayrollReopenRevision).where(
                PayrollReopenRevision.original_detail_id.in_(originals),
            ))
            await db.execute(delete(PayrollTask).where(PayrollTask.id == previous_id))
            await db.execute(delete(Employee).where(Employee.id == other_id))


async def register(sample, db, task_id, employee_id):
    cookie = sample.b.cookies['session_id']
    request = Request({'type': 'http', 'headers': [(b'cookie', f'session_id={cookie}'.encode())]})
    principal = await get_current_principal(request, db)
    return await register_payroll_reopen_revision(
        db, request, principal, task_id=task_id, employee_id=employee_id,
        request_key=uuid4().hex, reason='核对合成原工资',
    )


async def trial(sample, employee_ids):
    return await sample.a.post('/api/v1/payroll/calculate', json={
        'period': '2027-01', 'scheme_id': sample.schemes[0], 'employee_ids': employee_ids,
    })


async def wait_for_database_lock(sample, holder_pid):
    while True:
        async with sample.factory() as db:
            is_waiting = await db.scalar(text(
                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND :holder = ANY(pg_blocking_pids(pid)))"
            ), {'holder': holder_pid})
        if is_waiting:
            return
        await asyncio.sleep(0.02)


async def read_payroll(sample, employee_ids):
    async with sample.factory() as db:
        queries = (
            select(PayrollTask.__table__).where(PayrollTask.scheme_id.in_(sample.schemes))
            .order_by(PayrollTask.id),
            select(PayrollDetail.__table__).where(PayrollDetail.employee_id.in_(employee_ids))
            .order_by(PayrollDetail.id),
            select(PayrollMonthStart.__table__).where(PayrollMonthStart.employee_id.in_(employee_ids))
            .order_by(PayrollMonthStart.employee_id, PayrollMonthStart.period),
            select(TaxLedger.__table__).where(TaxLedger.employee_id.in_(employee_ids)).order_by(TaxLedger.id),
        )
        return [(await db.execute(query)).all() for query in queries]


@pytest.mark.asyncio
async def test_reopen_wins_mixed_trial_waits_and_saves_no_payroll(adjacent_payroll):
    sample, other_id, employee_no, previous_id = adjacent_payroll
    employees = [sample.eid, other_id]
    before = await read_payroll(sample, employees)
    competing = None
    try:
        async with sample.factory.begin() as db:
            revision = await register(sample, db, previous_id, other_id)
            assert revision.review_status == 'pending_review'
            holder_pid = await db.scalar(text('SELECT pg_backend_pid()'))
            competing = asyncio.create_task(trial(sample, employees))
            await asyncio.wait_for(wait_for_database_lock(sample, holder_pid), timeout=15)
    finally:
        if competing is not None:
            blocked = await asyncio.wait_for(competing, timeout=20)

    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['code'] == 'PAYROLL_PREVIOUS_REOPEN_PENDING'
    assert employee_no in blocked.json()['message'] and '可缩小员工范围' in blocked.json()['message']
    assert await read_payroll(sample, employees) == before

    allowed = await trial(sample, [sample.eid])
    assert allowed.status_code == 200, allowed.text
    reader, login = await sample.login(is_admin=True)
    assert login.status_code == 200, login.text
    listed = await reader.get('/api/v1/payroll/tasks', params={'period': '2027-01'})
    assert listed.status_code == 200, listed.text
    saved = [row for row in listed.json() if row['id'] == allowed.json()['task_id']]
    assert len(saved) == 1 and saved[0]['employee_count'] == 1
    async with sample.factory() as db:
        assert (await db.scalars(select(PayrollMonthStart.employee_id).where(
            PayrollMonthStart.period == '2027-01', PayrollMonthStart.employee_id.in_(employees),
        ))).all() == [sample.eid]
    assert (await read_payroll(sample, employees))[-1] == before[-1]


@pytest.mark.asyncio
async def test_trial_wins_waiting_reopen_sees_committed_january(adjacent_payroll, monkeypatch):
    sample, _, _, previous_id = adjacent_payroll
    original = payroll_month_start.record_payroll_month_starts
    holder = asyncio.get_running_loop().create_future()
    finish = asyncio.Event()

    async def pause_trial(db, task_id):
        await original(db, task_id)
        holder.set_result(await db.scalar(text('SELECT pg_backend_pid()')))
        await finish.wait()

    async def try_to_reopen():
        try:
            async with sample.factory.begin() as db:
                await register(sample, db, previous_id, sample.eid)
        except ApiError as exc:
            return exc.code

    monkeypatch.setattr(payroll_month_start, 'record_payroll_month_starts', pause_trial)
    first = asyncio.create_task(trial(sample, [sample.eid]))
    requests = [first]
    try:
        holder_pid = await asyncio.wait_for(asyncio.shield(holder), timeout=15)
        requests.append(asyncio.create_task(try_to_reopen()))
        await asyncio.wait_for(wait_for_database_lock(sample, holder_pid), timeout=15)
    finally:
        finish.set()
        responses = await asyncio.wait_for(asyncio.gather(*requests, return_exceptions=True), timeout=20)

    calculated, refused = responses
    assert calculated.status_code == 200, calculated.text
    assert refused == 'PAYROLL_REOPEN_NEXT_MONTH_STARTED'
    async with sample.factory() as db:
        assert await db.get(PayrollMonthStart, (sample.eid, '2027-01')) is not None
        assert await db.scalar(select(PayrollReopenRevision.id).join(
            PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
        ).where(PayrollDetail.task_id == previous_id)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['cancelled', 'draft_detail', 'unlocked_task', 'wrong_period', 'older_month'])
async def test_only_pending_reopen_of_previous_locked_payroll_blocks_trial(adjacent_payroll, state):
    sample, _, _, previous_id = adjacent_payroll
    async with sample.factory.begin() as db:
        revision = await register(sample, db, previous_id, sample.eid)
        revision_id = revision.id
        detail_id = revision.original_detail_id

    if state == 'cancelled':
        cancelled = await sample.b.post(
            f'/api/v1/payroll/tasks/{previous_id}/reopen/revisions/{revision_id}/cancel',
            json={'employee_id': sample.eid, 'reason': '隔离测试取消待核对修订'},
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()['status'] == 'cancelled'
    else:
        # 在隔离库构造与有效重开条件不相符的历史明细和任务。
        async with sample.factory.begin() as db:
            task = await db.get(PayrollTask, previous_id)
            detail = await db.get(PayrollDetail, detail_id)
            if state == 'draft_detail':
                detail.status = 'draft'
            elif state == 'unlocked_task':
                task.status = 'calculated'
            elif state == 'wrong_period':
                detail.period = '2026-11'
            else:
                task.period = detail.period = '2026-10'

    result = await trial(sample, [sample.eid])
    assert result.status_code == 200, result.text
    async with sample.factory() as db:
        assert await db.get(PayrollMonthStart, (sample.eid, '2027-01')) is not None
