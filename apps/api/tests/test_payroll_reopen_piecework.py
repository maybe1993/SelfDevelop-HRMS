"""用服务器隔离库核对工资重开时只能保留原已审核的计件依据。"""

from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.payroll import PayrollDetail, SalaryItem
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.piecework import PieceworkPrice, PieceworkReview, PieceworkSheet, PieceworkVersion
from app.models.system import Employee
from app.services.piecework import approved_basis, version_payload
from app.services.rule_versions import digest
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS, VISIBLE, change_salary, lock_request, read_receipt, register, relock_storage,
    remove_synthetic_history, save_trial,
)
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401
from tests.test_piecework import ROOT, approve, line, payload, piecework_state, submit  # noqa: F401


PIECE_NAME = '已审核计件收入'


@pytest_asyncio.fixture
async def locked_piecework(piecework_state, request):
    sample = piecework_state
    task_id = sample.tids[0]
    quantities = getattr(request, 'param', ('250.125', '3.5'))
    try:
        version_id = await submit(sample, payload(sample, rows=[
            line(quantities[0]), line(quantities[1], '4', '合成第二项目'),
        ]))
        reviewed = await approve(sample, version_id)
        assert reviewed.status_code == 200, reviewed.text
        recalculated = await sample.retrial(0)
        assert recalculated.status_code == 200, recalculated.text
        assert recalculated.json()['task_id'] == task_id
        original = await _lock(sample, task_id)
        assert original.piecework_payroll_basis['version_id'] == version_id
        yield sample, original, f'/api/v1/payroll/tasks/{task_id}/reopen'
    finally:
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid)
            await remove_synthetic_history(db, sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))


async def piecework_rows(sample, sheet_id):
    async with sample.factory() as db:
        queries = (
            select(PieceworkSheet.__table__).where(PieceworkSheet.id == sheet_id),
            select(PieceworkVersion.__table__).where(PieceworkVersion.sheet_id == sheet_id)
            .order_by(PieceworkVersion.id),
            select(PieceworkReview.__table__).join(PieceworkVersion).where(PieceworkVersion.sheet_id == sheet_id)
            .order_by(PieceworkReview.id),
            select(PieceworkPrice.__table__).where(PieceworkPrice.department_id == sample.did)
            .order_by(PieceworkPrice.id),
        )
        return [(await db.execute(query)).all() for query in queries]


async def saved_trial_rows(sample, revision_id):
    async with sample.factory() as db:
        result = await db.execute(select(PayrollReopenTrial.__table__).where(
            PayrollReopenTrial.revision_id == revision_id,
        ).order_by(PayrollReopenTrial.id))
        return result.all()


@pytest.mark.asyncio
@pytest.mark.parametrize(('locked_piecework', 'amount'), [
    (('250.125', '3.5'), Decimal('600.69')),
    (('0', '0'), Decimal('0.00')),
], indirect=['locked_piecework'], ids=['approved-nonzero', 'approved-zero'])
async def test_relock_reprices_monthly_salary_and_keeps_the_exact_reviewed_piecework(locked_piecework, amount):
    sample, original, base = locked_piecework
    proof = original.piecework_payroll_basis
    assert original.gross_pay == Decimal('100000') + amount
    assert len(proof['parameters']['lines']) == 2 and Decimal(proof['amount']) == amount
    source_before = await piecework_rows(sample, proof['sheet_id'])
    wages_before = await protected_rows(sample)
    detail_url = f'/api/v1/payroll/details/{original.id}'
    original_detail = await sample.b.get(detail_url)
    assert original_detail.status_code == 200, original_detail.text

    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    revision = await register(writer, base, sample.eid, 'open-piecework-relock')
    trial_url = f"{base}/revisions/{revision['id']}/trial"
    requested_change = payload(sample, rows=[line('300', '3.4567')])
    requested_change['entries'][0]['expected_version_id'] = proof['version_id']
    denied = await sample.a.post(ROOT + '/batches', json=requested_change)
    assert denied.status_code == 409 and denied.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED', denied.text
    assert '工资调整单' in denied.text
    assert await piecework_rows(sample, proof['sheet_id']) == source_before

    await change_salary(sample, '110000')
    saved = await save_trial(writer, trial_url, sample.eid, 'save-piecework-relock')
    assert Decimal(saved['original']['gross_pay']) == Decimal('100000') + amount
    assert Decimal(saved['proposed']['gross_pay']) == Decimal('110000') + amount
    assert Decimal(saved['proposed']['tax']) == original.tax + 1000
    assert Decimal(saved['proposed']['net_pay']) == original.net_pay + 9000
    [item] = [row for row in saved['items'] if row['name'] == PIECE_NAME]
    assert item['item_type'] == 'income' and Decimal(item['amount']) == amount
    [trial] = await saved_trial_rows(sample, revision['id'])
    assert trial.snapshot['calculation']['piecework'] == proof
    assert await protected_rows(sample) == wages_before

    lock_url = trial_url + '/lock'
    locked = await writer.post(lock_url, json=lock_request(saved, 'lock-piecework'))
    assert locked.status_code == 200, locked.text
    receipt = locked.json()
    replacement_id = receipt['replacement_detail_id']
    assert replacement_id != original.id and receipt['original_detail_id'] == original.id
    assert Decimal(receipt['net_difference']) == 9000

    reader, logged = await sample.login(is_admin=True)
    assert logged.status_code == 200, logged.text
    assert reader.cookies['session_id'] != writer.cookies['session_id']
    assert await read_receipt(reader, lock_url, sample.eid) == receipt
    original_readback = await reader.get(detail_url)
    assert original_readback.status_code == 200 and original_readback.json() == original_detail.json()
    current = await reader.get(f'/api/v1/payroll/tasks/{original.task_id}/details')
    assert current.status_code == 200, current.text
    [current_detail] = current.json()['items']
    assert (current_detail['id'], current_detail['status']) == (replacement_id, 'locked')
    revised = await reader.get(f'/api/v1/payroll/details/{replacement_id}')
    assert revised.status_code == 200, revised.text
    assert revised.json()['piecework_explanation'] == original_detail.json()['piecework_explanation']
    assert revised.json()['piecework_explanation']['lines'] == proof['parameters']['lines']

    tasks, details, items, ledgers = await protected_rows(sample)
    assert tasks == wages_before[0]
    assert [row for row in details if row.id != replacement_id] == wages_before[1]
    assert [row for row in items if row.detail_id != replacement_id] == wages_before[2]
    [replacement] = [row for row in details if row.id == replacement_id]
    assert (replacement.original_detail_id, replacement.revision_no, replacement.piecework_payroll_basis) == (
        original.id, original.revision_no + 1, proof,
    )
    assert (replacement.gross_pay, replacement.tax, replacement.net_pay) == (
        original.gross_pay + 10000, original.tax + 1000, original.net_pay + 9000,
    )
    [old_item] = [row for row in items if row.detail_id == original.id and row.item_code == 'PIECE']
    [new_item] = [row for row in items if row.detail_id == replacement_id and row.item_code == 'PIECE']
    for field in ('item_name', 'item_type', 'formula_used', 'amount', 'rule_version'):
        assert getattr(new_item, field) == getattr(old_item, field)
    [before_ledger], [after_ledger] = wages_before[3], ledgers
    assert after_ledger.version == before_ledger.version + 1
    assert after_ledger.cumulative_income == before_ledger.cumulative_income + 10000
    assert after_ledger.cumulative_tax_paid == before_ledger.cumulative_tax_paid + 1000
    assert await saved_trial_rows(sample, revision['id']) == [trial]
    assert await piecework_rows(sample, proof['sheet_id']) == source_before


async def inject_piecework_discrepancy(sample, original, discrepancy):
    """模拟演示数据缺损，范围限到该员工的原版本和本次方案。"""
    proof = original.piecework_payroll_basis
    async with sample.factory.begin() as db:
        database = await db.scalar(text('SELECT current_database()'))
        person = await db.get(Employee, sample.eid)
        assert database.startswith(('isolated', 'hs02_'))
        assert person.employee_no.startswith('PT-') and person.name == '工资事务合成员工'
        sheet = await db.get(PieceworkSheet, proof['sheet_id'])
        assert (sheet.employee_id, sheet.period) == (sample.eid, original.period)
        version = await db.get(PieceworkVersion, proof['version_id'])
        review = await db.get(PieceworkReview, proof['review']['id'])
        assert version.sheet_id == sheet.id and review.version_id == version.id
        if discrepancy == 'missing-review':
            await db.delete(review)
        elif discrepancy == 'different-version':
            appended = PieceworkVersion(sheet_id=sheet.id, version=version.version + 1,
                previous_version_id=version.id, request_key=f'{uuid4()}:{sample.eid}',
                created_by=version.created_by, source_type=version.source_type,
                reason='合成版本不一致，同数量、单价及金额', lines=deepcopy(version.lines), amount=version.amount)
            appended.digest = digest(version_payload(appended))
            db.add(appended)
            await db.flush()
            db.add(PieceworkReview(version_id=appended.id, actor_id=review.actor_id, action='approved',
                reason='合成验证另一版本已审核', version_digest=appended.digest))
        else:
            assert discrepancy == 'changed-item'
            item = await db.scalar(select(SalaryItem).where(
                SalaryItem.scheme_id == sample.schemes[0], SalaryItem.code == 'PIECE',
            ))
            item.code = 'PIECE_REPLACED'


@pytest.mark.asyncio
@pytest.mark.parametrize('discrepancy', ['missing-review', 'different-version', 'changed-item'])
async def test_reopen_refuses_piecework_discrepancy_and_preserves_saved_draft_and_pending(locked_piecework, discrepancy):
    sample, original, base = locked_piecework
    selected = {'employee_id': sample.eid}
    proof = original.piecework_payroll_basis
    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    revision = await register(writer, base, sample.eid, 'open-piecework-discrepancy')
    trial_url = f"{base}/revisions/{revision['id']}/trial"
    await change_salary(sample, '110000')
    saved = await save_trial(writer, trial_url, sample.eid, 'save-before-discrepancy')
    lock_url = trial_url + '/lock'
    pending_before = await sample.b.post(base + '/preview', json={'employee_ids': [sample.eid]})
    assert pending_before.status_code == 200, pending_before.text
    draft_before = await sample.b.get(trial_url + '/saved', params=selected)
    assert draft_before.status_code == 200, draft_before.text
    assert draft_before.json()['saved_trial'] == saved['saved_trial']
    assert draft_before.json()['calculation_ref'] == saved['calculation_ref']
    before = await protected_rows(sample)
    storage_before = await relock_storage(sample, original.task_id)
    saved_before = await saved_trial_rows(sample, revision['id'])

    await inject_piecework_discrepancy(sample, original, discrepancy)
    if discrepancy == 'different-version':
        async with sample.factory() as db:
            current_proof = await approved_basis(db, sample.eid, original.period)
        assert current_proof['version_id'] != proof['version_id']
        assert current_proof['parameters']['lines'] == proof['parameters']['lines']
        assert current_proof['amount'] == proof['amount']
    source = await piecework_rows(sample, proof['sheet_id'])
    for url, request_body in (
        (trial_url, selected),
        (trial_url + '/save', {**selected, 'calculation_ref': saved['calculation_ref'],
                               'request_key': 'save-after-discrepancy'}),
        (lock_url, lock_request(saved, 'lock-after-discrepancy')),
    ):
        denied = await writer.post(url, json=request_body)
        assert denied.status_code == 409, denied.text
        assert denied.json()['code'] == 'PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW', denied.text

        reader, logged = await sample.login(is_admin=True)
        assert logged.status_code == 200, logged.text
        assert reader.cookies['session_id'] != writer.cookies['session_id']
        pending = await reader.post(base + '/preview', json={'employee_ids': [sample.eid]})
        assert pending.status_code == 200 and pending.json() == pending_before.json()
        [target] = pending.json()['items']
        assert target['detail_id'] == original.id and not target['can_register']
        assert [(row['id'], row['status']) for row in target['revisions']] == [(revision['id'], 'pending_review')]
        assert await read_receipt(reader, lock_url, sample.eid) is None
        draft = await reader.get(trial_url + '/saved', params=selected)
        assert draft.status_code == 200 and draft.json() == draft_before.json()
        assert await protected_rows(sample) == before
        assert await relock_storage(sample, original.task_id) == storage_before
        assert await saved_trial_rows(sample, revision['id']) == saved_before
        assert await piecework_rows(sample, proof['sheet_id']) == source
