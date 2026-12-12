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
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollMonthStart, PayrollTask, TaxLedger
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Department, Employee
from app.services import payroll_month_start
from app.services.payroll_reopen import register_payroll_reopen_revision
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401
from tests.test_sick_leave_payroll_role_scope import another_department_account


@pytest_asyncio.fixture
async def adjacent_payroll(payroll_transactions):
    sample = payroll_transactions
    employee_no = 'PENDING-' + uuid4().hex[:12]
    async with sample.factory.begin() as db:
        department_a = Department(code=employee_no + '-A', name='补算测试部门甲')
        department_b = Department(code=employee_no + '-B', name='补算测试部门乙')
        db.add_all([department_a, department_b])
        await db.flush()
        department_ids = [department_a.id, department_b.id]
        employee_b = await db.get(Employee, sample.eid)
        prior_department = employee_b.department_id
        employee_b.department_id = department_b.id
        other = Employee(employee_no=employee_no, name='重开保护合成员工', status='active',
                         hire_date=datetime(2026, 11, 1, tzinfo=timezone.utc), department_id=department_a.id)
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
        original_enrollment = await db.scalar(select(EmployeeInsurance).where(
            EmployeeInsurance.employee_id == sample.eid,
        ))
        db.add_all([
            SalaryProfile(employee_id=other_id, effective_from=date(2026, 1, 1),
                          monthly_salary=Decimal('100000')),
            EmployeeInsurance(employee_id=other_id, policy_id=original_enrollment.policy_id,
                              effective_from=original_enrollment.effective_from,
                              declared_base=original_enrollment.declared_base, base_year=original_enrollment.base_year),
        ])
        source = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == sample.eid))
        for employee_id in (sample.eid, other_id):
            for offset in range(31):
                day = date(2027, 1, 1) + timedelta(days=offset)
                db.add(ShiftSchedule(employee_id=employee_id, work_date=day, shift_id=shift_id))
                db.add_all(PunchRecord(
                    employee_id=employee_id, work_date=day, punch_type=side, punch_minute=minute,
                    source_system='csv', external_id=f'reopen-{employee_id}-{day}-{side}', content_hash='a'*64,
                ) for side, minute in [('punch_in', 540), ('punch_out', 1080)])
            db.add(PayrollTaxInput(
                employee_id=employee_id, period='2027-01', policy_id=source.policy_id, version=1,
                created_by=sample.aid, reason='隔离测试新年期初', parameters=deepcopy(source.parameters),
            ))
    try:
        refreshed = await sample.a.post('/api/v1/attendance/calculate', json={
            'start_date': '2027-01-01', 'end_date': '2027-01-31', 'employee_ids': [sample.eid, other_id],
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
            await db.execute(delete(PayrollTask).where(
                PayrollTask.scheme_id.in_(sample.schemes), PayrollTask.period == '2027-01',
            ))
            await db.execute(delete(PayrollTaxInput).where(PayrollTaxInput.employee_id == other_id))
            await db.execute(delete(Employee).where(Employee.id == other_id))
            employee_b = await db.get(Employee, sample.eid)
            employee_b.department_id = prior_department
            await db.flush()
            await db.execute(delete(Department).where(Department.id.in_(department_ids)))


async def register(sample, db, task_id, employee_id):
    cookie = sample.b.cookies['session_id']
    request = Request({'type': 'http', 'headers': [(b'cookie', f'session_id={cookie}'.encode())]})
    principal = await get_current_principal(request, db)
    return await register_payroll_reopen_revision(
        db, request, principal, task_id=task_id, employee_id=employee_id,
        request_key=uuid4().hex, reason='核对合成原工资',
    )


async def trial(sample, employee_ids, *, client=None):
    return await (sample.a if client is None else client).post('/api/v1/payroll/calculate', json={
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


@pytest.mark.asyncio
@pytest.mark.parametrize('main_locked', [False, True])
async def test_cancelled_reopen_allows_disjoint_trial_without_changing_main_batch(adjacent_payroll, main_locked):
    sample, employee_a, _, previous_id = adjacent_payroll
    employee_b = sample.eid
    with_main = [employee_a, employee_b]
    async with sample.factory.begin() as db:
        revision = await register(sample, db, previous_id, employee_a)
        revision_id = revision.id

    main = await trial(sample, [employee_b])
    assert main.status_code == 200, main.text
    main_id = main.json()['task_id']
    if main_locked:
        locked = await sample.a.post(f'/api/v1/payroll/tasks/{main_id}/lock', json={})
        assert locked.status_code == 200, locked.text

    main_tasks_before, main_details_before, starts_before, ledger_before = await read_payroll(sample, with_main)
    async with sample.factory() as db:
        item_query = select(PayrollDetailItem.__table__).join(
            PayrollDetail, PayrollDetail.id == PayrollDetailItem.detail_id,
        ).where(PayrollDetail.task_id == main_id).order_by(PayrollDetailItem.id)
        main_items_before = (await db.execute(item_query)).all()
        assert main_items_before
    cancelled = await sample.b.post(
        f'/api/v1/payroll/tasks/{previous_id}/reopen/revisions/{revision_id}/cancel',
        json={'employee_id': employee_a, 'reason': '原工资复核完毕，取消重开'},
    )
    assert cancelled.status_code == 200, cancelled.text

    permissions = ['payroll:read', 'payroll:calculate']
    async with another_department_account(sample, employee_id=employee_a, permissions=permissions) as login:
        specialist = await login()
        hidden = await specialist.get(f'/api/v1/payroll/tasks/{main_id}/details')
        assert hidden.status_code == 404, hidden.text
        async with sample.factory.begin() as db:
            person = await db.get(Employee, employee_a)
            unused = Employee(employee_no=uuid4().hex, name='未试算的同部门员工',
                              hire_date=person.hire_date, department_id=person.department_id, status='active')
            db.add(unused)
            await db.flush()
            unused_id = unused.id
        try:
            unrelated = await trial(sample, [employee_a, unused_id], client=specialist)
            assert unrelated.status_code == 404, unrelated.text
            assert await read_payroll(sample, with_main) == (
                main_tasks_before, main_details_before, starts_before, ledger_before,
            )
        finally:
            async with sample.factory.begin() as db:
                await db.execute(delete(Employee).where(Employee.id == unused_id))
        retaken = await trial(sample, [employee_a], client=specialist)
        assert retaken.status_code == 200, retaken.text
        separate_id = retaken.json()['task_id']
        assert separate_id != main_id and retaken.json()['reused_task'] is False

        verifying = await login()
        reread = await verifying.get(f'/api/v1/payroll/tasks/{separate_id}/details')
        assert reread.status_code == 200, reread.text
        rows = reread.json()['items']
        assert len(rows) == 1 and rows[0]['employee_id'] == employee_a
        listed = await verifying.get('/api/v1/payroll/tasks', params={'period': '2027-01'})
        assert listed.status_code == 200, listed.text
        assert [(row['id'], row['reopen_followup']) for row in listed.json()] == [(separate_id, True)]

        repeated = await trial(sample, [employee_a], client=verifying)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()['task_id'] == separate_id and repeated.json()['reused_task'] is True

    after_retrial = await read_payroll(sample, with_main)
    overlapping = await trial(sample, with_main)
    assert overlapping.status_code == 404, overlapping.text
    assert await read_payroll(sample, with_main) == after_retrial

    tasks, details, starts, ledger = after_retrial
    assert [row for row in tasks if row.id != separate_id] == main_tasks_before
    assert [row for row in details if row.task_id != separate_id] == main_details_before
    assert {row.employee_id for row in starts if row.period == '2027-01'} == {employee_a, employee_b}
    assert ledger == ledger_before
    async with sample.factory() as db:
        assert (await db.execute(item_query)).all() == main_items_before


@pytest.mark.asyncio
async def test_normal_mismatched_scope_still_refuses_to_make_a_second_batch(adjacent_payroll):
    sample, employee_a, _, _ = adjacent_payroll
    main = await trial(sample, [sample.eid])
    assert main.status_code == 200, main.text
    before = await read_payroll(sample, [sample.eid, employee_a])
    refused = await trial(sample, [employee_a])
    assert refused.status_code == 404, refused.text
    assert '已有不同的员工范围' in refused.json()['message']
    assert await read_payroll(sample, [sample.eid, employee_a]) == before


@pytest.mark.asyncio
async def test_even_cancelled_requests_cannot_duplicate_an_existing_batch(adjacent_payroll):
    sample, employee_a, _, previous_id = adjacent_payroll
    selected = [sample.eid, employee_a]
    for employee_id in selected:
        async with sample.factory.begin() as db:
            revision = await register(sample, db, previous_id, employee_id)
            revision_id = revision.id
        cancelled = await sample.b.post(
            f'/api/v1/payroll/tasks/{previous_id}/reopen/revisions/{revision_id}/cancel',
            json={'employee_id': employee_id, 'reason': '本期工资已核对'},
        )
        assert cancelled.status_code == 200, cancelled.text
    main = await trial(sample, [sample.eid])
    assert main.status_code == 200, main.text
    before = await read_payroll(sample, selected)
    overlapping = await trial(sample, selected)
    assert overlapping.status_code == 409, overlapping.text
    assert overlapping.json()['code'] == 'PAYROLL_TRIAL_SCOPE_OVERLAP'
    assert await read_payroll(sample, selected) == before
