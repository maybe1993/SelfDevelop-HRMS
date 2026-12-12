"""在服务器隔离库核对工资修订档案及原工资的后续读取。"""

import asyncio
from copy import deepcopy
from uuid import uuid4

from fastapi import Request
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError

from app.api.auth import ApiError
from app.api.deps import Forbidden, get_current_principal
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollTask, PayslipIssue
from app.models.payroll_bank import PayrollBankExport, PayrollBankExportLine
from app.models.payroll_reopen import PayrollReopenRevision
from app.services.payroll_month_start import record_payroll_month_starts
from app.services.payroll_reopen import register_payroll_reopen_revision
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_bank_exports import bank, form, history, path  # noqa: F401


@pytest_asyncio.fixture
async def original_batch(bank):
    sample = bank
    yield sample
    async with sample.factory.begin() as db:
        details = select(PayrollDetail.id).where(PayrollDetail.task_id == sample.task_id)
        await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.original_detail_id.in_(details)))
        await db.execute(delete(PayrollTask).where(
            PayrollTask.scheme_id == sample.scheme_id, PayrollTask.id != sample.task_id,
        ))


async def register(sample, db, key, reason='原工资需要重新核对', *, client=None, employee_id=None):
    cookie = (client if client is not None else sample.a).cookies['session_id']
    request = Request({'type': 'http', 'headers': [(b'cookie', f'session_id={cookie}'.encode())]})
    principal = await get_current_principal(request, db)
    return await register_payroll_reopen_revision(
        db, request, principal, task_id=sample.task_id,
        employee_id=sample.cd_people[0] if employee_id is None else employee_id,
        request_key=key, reason=reason,
    )


async def original_rows(sample):
    async with sample.factory() as db:
        details = select(PayrollDetail.id).where(PayrollDetail.task_id == sample.task_id)
        exports = select(PayrollBankExport.id).where(PayrollBankExport.task_id == sample.task_id)
        queries = (
            select(PayrollTask).where(PayrollTask.id == sample.task_id),
            select(PayrollDetail).where(PayrollDetail.id.in_(details)).order_by(PayrollDetail.id),
            select(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(details)).order_by(PayrollAdjustment.id),
            select(PayslipIssue).where(PayslipIssue.detail_id.in_(details)).order_by(PayslipIssue.id),
            select(PayrollBankExport).where(PayrollBankExport.id.in_(exports)).order_by(PayrollBankExport.id),
            select(PayrollBankExportLine).where(PayrollBankExportLine.export_id.in_(exports))
                .order_by(PayrollBankExportLine.export_id, PayrollBankExportLine.detail_id),
        )
        return [
            [tuple(deepcopy(getattr(row, column.key)) for column in row.__table__.columns)
             for row in (await db.scalars(query)).all()]
            for query in queries
        ]


@pytest.mark.asyncio
async def test_revision_registration_preserves_original_wages_and_readback(original_batch):
    sample = original_batch
    owner, colleague = sample.cd_people
    for employee_id, number in zip((owner, colleague), ('000000046503300', '000000046504400'), strict=True):
        assert (await sample.a.put(path(employee_id), json=form(number))).status_code == 200
    assert (await sample.a.post(history(sample))).status_code == 200
    async with sample.factory() as db:
        detail_id = await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == sample.task_id, PayrollDetail.employee_id == owner,
        ))
    assert (await sample.a.post(f'/api/v1/payroll/details/{detail_id}/payslip')).status_code == 201
    employee = await role_login(sample, ['portal:access'], {})
    payslip_path = f'/api/v1/payroll/my/payslips/{detail_id}'
    assert (await employee.post(payslip_path + '/acknowledge')).status_code == 200
    original = (await employee.get(payslip_path)).json()
    assert original['acknowledged'] is True
    before = await original_rows(sample)

    async with sample.factory.begin() as db:
        revision = await register(sample, db, 'reopen-original', '  核对当月工资  ')
        revision_id = revision.id
        assert revision.original_detail_id == detail_id
        assert revision.revision_no == 2 and revision.review_status == 'pending_review'
        assert revision.replacement_detail_id is None and revision.actor_user_id == sample.aid
        assert revision.reason == '核对当月工资'
    async with sample.factory.begin() as db:
        assert (await register(sample, db, 'reopen-original', '核对当月工资')).id == revision_id
    async with sample.factory.begin() as db:
        with pytest.raises(ApiError) as error:
            await register(sample, db, 'reopen-original', '另一原因')
        assert error.value.code == 'PAYROLL_REOPEN_REQUEST_CONFLICT'
        with pytest.raises(ApiError) as error:
            await register(sample, db, 'reopen-original', '核对当月工资', employee_id=colleague)
        assert error.value.code == 'PAYROLL_REOPEN_REQUEST_CONFLICT'

    assert await original_rows(sample) == before
    reread = await employee.get(payslip_path)
    assert reread.status_code == 200 and reread.json() == original


@pytest.mark.asyncio
async def test_new_revision_gets_database_id_before_a_trial_exists(original_batch):
    sample = original_batch
    async with sample.factory() as db:
        original = await db.scalar(select(PayrollDetail).where(
            PayrollDetail.task_id == sample.task_id, PayrollDetail.employee_id == sample.cd_people[0],
        ))
        revision = PayrollReopenRevision(
            original_detail_id=original.id, revision_no=2, request_key=uuid4().hex,
            actor_user_id=sample.aid, actor_login='payroll-test', reason='登记新的工资修订',
        )
        db.add(revision)
        await db.flush()
        assert revision.id > 0 and revision.saved_trial_id is None
        await db.refresh(revision)
        assert revision.review_status == 'pending_review'
        await db.rollback()


@pytest.mark.asyncio
async def test_revision_competitors_share_one_original_registration(original_batch):
    sample = original_batch

    async def attempt(key, *, holder=None, proceed=None):
        try:
            async with sample.factory.begin() as db:
                revision = await register(sample, db, key)
                if holder is not None:
                    holder.set_result(await db.scalar(text('SELECT pg_backend_pid()')))
                    await proceed.wait()
                return revision.id
        except ApiError as error:
            return error.code

    async def wait_for_database_lock(holder_pid):
        while True:
            async with sample.factory() as db:
                blocked = await db.scalar(text(
                    "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND :holder = ANY(pg_blocking_pids(pid)))"
                ), {'holder': holder_pid})
            if blocked:
                return
            await asyncio.sleep(0.02)

    holder = asyncio.get_running_loop().create_future()
    proceed = asyncio.Event()
    first = asyncio.create_task(attempt('first', holder=holder, proceed=proceed))
    competing = []
    try:
        await asyncio.wait_for(asyncio.shield(holder), timeout=15)
        competing = [
            asyncio.create_task(attempt('first')),
            asyncio.create_task(attempt('different')),
        ]
        await asyncio.wait_for(wait_for_database_lock(holder.result()), timeout=15)
    finally:
        proceed.set()
        results = await asyncio.wait_for(asyncio.gather(first, *competing, return_exceptions=True), timeout=20)

    assert isinstance(results[0], int)
    assert results == [results[0], results[0], 'PAYROLL_REOPEN_ALREADY_REGISTERED']
    async with sample.factory() as db:
        originals = select(PayrollDetail.id).where(PayrollDetail.task_id == sample.task_id)
        assert (await db.scalars(select(PayrollReopenRevision.id).where(
            PayrollReopenRevision.original_detail_id.in_(originals),
        ))).all() == [results[0]]


@pytest.mark.asyncio
async def test_revision_registration_rechecks_next_month_and_keeps_replacement_unopened(original_batch):
    sample = original_batch
    ordinary = await role_login(sample, ['payroll:read'], {'payroll:view_amount': {'payroll': 'visible'}})
    async with sample.factory.begin() as db:
        with pytest.raises(Forbidden) as error:
            await register(sample, db, 'ordinary', client=ordinary)
        assert error.value.permission == 'payroll:reopen'

        following = PayrollTask(period='2026-12', scheme_id=sample.scheme_id, status='calculated',
                                idempotency_key=uuid4().hex)
        db.add(following)
        await db.flush()
        db.add(PayrollDetail(task_id=following.id, employee_id=sample.cd_people[1], period=following.period))
        await db.flush()
        await record_payroll_month_starts(db, following.id)
        following_id = following.id

    async with sample.factory.begin() as db:
        with pytest.raises(ApiError) as error:
            await register(sample, db, 'blocked', employee_id=sample.cd_people[1])
        assert error.value.code == 'PAYROLL_REOPEN_NEXT_MONTH_STARTED'
        revision = await register(sample, db, 'permitted')
        revision_id = revision.id
        following_detail_id = await db.scalar(select(PayrollDetail.id).where(
            PayrollDetail.task_id == following_id,
        ))

    with pytest.raises(IntegrityError):
        async with sample.factory.begin() as db:
            await db.execute(update(PayrollReopenRevision).where(PayrollReopenRevision.id == revision_id)
                             .values(replacement_detail_id=following_detail_id))
    async with sample.factory() as db:
        saved = await db.get(PayrollReopenRevision, revision_id)
        assert saved.replacement_detail_id is None and saved.review_status == 'pending_review'
