"""服务器隔离库复验离职后整月继续计薪时的零元计件及工资重锁。"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.models.attendance import DailyAttendance, PunchRecord, ShiftSchedule
from app.models.payroll import PayrollDetail
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.piecework import PieceworkReview, PieceworkSheet, PieceworkVersion
from app.services.rule_versions import digest
from tests.rbac_client import patch_user
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_last_pay_date import calculate, set_dates
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS, VISIBLE, change_salary, lock_request, read_receipt, register,
    relock_storage, remove_synthetic_history, save_trial,
)
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401
from tests.test_piecework import approve, line, payload, piecework_state, set_piecework_price, submit  # noqa: F401


PERIOD = '2026-12'
MONTH_START = date(2026, 12, 1)
LAST_WORK = date(2026, 11, 15)
LAST_PAY = date(2026, 12, 31)


async def source_records(sample):
    async with sample.factory() as db:
        queries = {
            'sheets': select(PieceworkSheet.__table__).where(PieceworkSheet.employee_id == sample.eid)
                .order_by(PieceworkSheet.id),
            'versions': select(PieceworkVersion.__table__).join(PieceworkSheet).where(
                PieceworkSheet.employee_id == sample.eid,
            ).order_by(PieceworkVersion.id),
            'reviews': select(PieceworkReview.__table__)
                .join(PieceworkVersion).join(PieceworkSheet).where(
                    PieceworkSheet.employee_id == sample.eid,
                ).order_by(PieceworkReview.id),
            'continued_attendance': select(DailyAttendance.id).where(
                DailyAttendance.employee_id == sample.eid, DailyAttendance.work_date >= MONTH_START,
            ),
            'continued_punches': select(PunchRecord.id).where(
                PunchRecord.employee_id == sample.eid, PunchRecord.work_date >= MONTH_START,
            ),
            'continued_schedule': select(ShiftSchedule.id).where(
                ShiftSchedule.employee_id == sample.eid, ShiftSchedule.work_date >= MONTH_START,
            ),
        }
        return {key: (await db.execute(query)).all() for key, query in queries.items()}


@pytest.mark.asyncio
async def test_full_continuation_month_relocks_with_zero_piecework_and_preserves_original_payroll(piecework_state):
    sample = piecework_state
    task_id = None
    try:
        # 在有实际工作日的月份录入并由另一位账号审核，验证这笔产量不会带入次月。
        await set_piecework_price(sample, '5', employee_id=sample.eid)
        version = await submit(sample, payload(sample, rows=[line('3', '5')]))
        review = await approve(sample, version)
        assert review.status_code == 200, review.text
        # 夹具最初把普通审核账号绑在演示工资员工上。后续薪资专员独立于这名离职员工。
        rebound = await patch_user(sample.a, sample.uid, {'employee_id': sample.other_eid})
        assert rebound.status_code == 200, rebound.text
        await set_dates(sample, work=LAST_WORK, pay=LAST_PAY)
        worked_trial = await calculate(sample, '2026-11')
        assert worked_trial.status_code == 200, worked_trial.text
        worked = await _lock(sample, worked_trial.json()['task_id'])
        assert worked.piecework_payroll_basis['policy'] == 'piecework-approved-v1'
        assert worked.piecework_payroll_basis['version_id'] == version
        assert Decimal(worked.piecework_payroll_basis['amount']) == 15
        sources = await source_records(sample)
        [sheet] = sources['sheets']
        assert sheet.period == '2026-11'
        assert not any(sources[key] for key in ('continued_attendance', 'continued_punches', 'continued_schedule'))

        initial = await calculate(sample, PERIOD)
        assert initial.status_code == 200, initial.text
        task_id = initial.json()['task_id']
        original = await _lock(sample, task_id)
        assert original.period == PERIOD and original.gross_pay == Decimal('100000')
        assert original.attendance_snapshot['days'] == 0
        employment = original.attendance_snapshot['payroll_employment']
        assert (employment['work_calendar_days'], employment['continuation_days']) == (0, 31)
        proof_fields = {
            'policy': 'piecework-no-work-dates-v1', 'employee_id': sample.eid, 'period': PERIOD,
            'last_work_date': LAST_WORK.isoformat(), 'last_pay_date': LAST_PAY.isoformat(),
            'start_date': MONTH_START.isoformat(), 'end_date': LAST_PAY.isoformat(), 'amount': '0.00',
        }
        proof = {**proof_fields, 'digest': digest(proof_fields)}
        assert original.piecework_payroll_basis == proof
        assert await source_records(sample) == sources

        writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
        original_url = f'/api/v1/payroll/details/{original.id}'
        old = await writer.get(original_url)
        assert old.status_code == 200, old.text
        old_explanation = old.json()['piecework_explanation']
        assert (old_explanation['period'], old_explanation['amount'], old_explanation['lines']) == (
            PERIOD, '0.00', [],
        )
        assert old_explanation['submitted_at'] is None and old_explanation['reviewed_at'] is None

        base = f'/api/v1/payroll/tasks/{task_id}/reopen'
        revision = await register(writer, base, sample.eid, 'reopen-zero-tail-piecework')
        assert revision['original_detail_id'] == original.id
        trial = f"{base}/revisions/{revision['id']}/trial"
        await change_salary(sample, '110000')
        before = await protected_rows(sample)
        storage_before = await relock_storage(sample, task_id)
        saved = await save_trial(writer, trial, sample.eid, 'save-zero-tail-piecework')
        assert Decimal(saved['original']['gross_pay']) == 100000
        assert Decimal(saved['proposed']['gross_pay']) == 110000
        [piece_item] = [item for item in saved['items'] if item['name'] == '已审核计件收入']
        assert piece_item['item_type'] == 'income' and Decimal(piece_item['amount']) == 0
        async with sample.factory() as db:
            draft = await db.get(PayrollReopenTrial, saved['saved_trial']['id'])
            assert draft.snapshot['calculation']['piecework'] == proof
            assert Decimal(draft.snapshot['calculation']['fields']['piecework_pay']) == 0
        assert await protected_rows(sample) == before
        assert await relock_storage(sample, task_id) == storage_before

        lock_url = trial + '/lock'
        relock_payload = lock_request(saved, 'lock-zero-tail-piecework')
        locked = await writer.post(lock_url, json=relock_payload)
        assert locked.status_code == 200, locked.text
        receipt = locked.json()
        replacement_id = receipt['replacement_detail_id']
        assert (receipt['original_detail_id'], receipt['period']) == (original.id, PERIOD)
        assert replacement_id != original.id
        reader, logged = await sample.login()
        assert logged.status_code == 200, logged.text
        assert reader.cookies['session_id'] != writer.cookies['session_id']
        assert await read_receipt(reader, lock_url, sample.eid) == receipt
        older = await reader.get(original_url)
        assert older.status_code == 200 and older.json() == old.json()
        new = await reader.get(f'/api/v1/payroll/details/{replacement_id}')
        assert new.status_code == 200, new.text
        assert new.json()['piecework_explanation'] == old_explanation
        current = await reader.get(f'/api/v1/payroll/tasks/{task_id}/details')
        assert current.status_code == 200, current.text
        [current_detail] = current.json()['items']
        assert (current_detail['id'], current_detail['status']) == (replacement_id, 'locked')
        renewed = await writer.post(lock_url, json=relock_payload)
        assert renewed.status_code == 200 and renewed.json() == receipt

        tasks, details, items, ledgers = await protected_rows(sample)
        assert tasks == before[0]
        assert [row for row in details if row.id != replacement_id] == before[1]
        assert [row for row in items if row.detail_id != replacement_id] == before[2]
        [replacement] = [row for row in details if row.id == replacement_id]
        assert (replacement.original_detail_id, replacement.revision_no, replacement.piecework_payroll_basis) == (
            original.id, original.revision_no + 1, proof,
        )
        assert replacement.attendance_snapshot == original.attendance_snapshot
        assert (replacement.gross_pay, replacement.tax, replacement.net_pay) == tuple(
            Decimal(saved['proposed'][key]) for key in ('gross_pay', 'tax', 'net_pay')
        )
        [zero] = [item for item in items if item.detail_id == replacement_id and item.item_code == 'PIECE']
        assert (zero.amount, zero.item_type, zero.formula_used) == (Decimal(0), 'income', 'piecework_pay')
        [old_ledger], [new_ledger] = before[3], ledgers
        assert (new_ledger.version, new_ledger.months_paid) == (old_ledger.version + 1, old_ledger.months_paid)
        assert new_ledger.cumulative_income - old_ledger.cumulative_income == 10000
        assert new_ledger.cumulative_tax_paid - old_ledger.cumulative_tax_paid == replacement.tax - original.tax
        storage = await relock_storage(sample, task_id)
        assert storage['generations'][:-1] == storage_before['generations']
        assert storage['generations'][-1].cause_detail_id == replacement_id
        assert await source_records(sample) == sources
    finally:
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.employee_id == sample.eid, PayrollDetail.task_id == task_id)
            await remove_synthetic_history(db, sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))
