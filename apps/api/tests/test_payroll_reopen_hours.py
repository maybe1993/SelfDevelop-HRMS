"""在服务器隔离库核对工资重开时保留已确认的综合工时结清。"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update

from app.api.auth import ApiError
from app.models.attendance import ComprehensiveHoursRule, PunchRecord
from app.models.comprehensive_hours import ComprehensiveHoursSettlement as Settlement
from app.models.payroll import PayrollCurrentDetail, PayrollDetail, SalaryItem
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.payroll_tax_generation import PayrollTaxGeneration
from app.models.system import Employee
from app.services import payroll_relock
from tests.test_comprehensive_hours_preview import BASE, ok
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import rates_case, recalculate_attendance, save_salary
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS, VISIBLE, lock_request, read_receipt, register, relock_storage,
    remove_synthetic_history, save_trial,
)
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401


PERIOD = '2026-11'
ITEM_CODE = 'CH_HOURS'
ITEM_NAME = '已确认综合工时'
FORMULA = 'comprehensive_overtime_minutes / 60 * hourly_rate'


@pytest_asyncio.fixture
async def locked_hours(rates_case):
    sample = rates_case
    task_id = sample.tids[0]
    rule_id = None
    body = {'employee_id': sample.eid, 'month': PERIOD}
    try:
        # 沿用工资夹具的排班与请假，去掉普通加班，以便真实确认超出综合工时标准的部分。
        async with sample.factory.begin() as db:
            await db.execute(update(PunchRecord).where(PunchRecord.employee_id == sample.eid,
                PunchRecord.work_date.in_((date(2026, 11, 2), date(2026, 11, 16))),
                PunchRecord.punch_type == 'punch_out').values(punch_minute=1080))
            db.add(SalaryItem(scheme_id=sample.schemes[0], code=ITEM_CODE, name=ITEM_NAME,
                formula=FORMULA, item_type='income'))
        await recalculate_attendance(sample)
        rule_id = ok(await sample.a.post(BASE, json={
            'name': f'合成工资重开工时{uuid4().hex}', 'scope_type': 'employee', 'scope_values': [sample.eid],
            'effective_month': PERIOD, 'cycle_months': 1, 'standard_hours': 12, 'overtime_out_mode': 'to_salary',
        }), 201)['id']
        rule_url = f'{BASE}/{rule_id}'
        preview = ok(await sample.a.post(rule_url + '/period-preview', json=body))
        assert preview['status'] == 'ready' and preview['default_salary_month'] == PERIOD
        assert preview['expected_salary_minutes'] > 0
        decision = {**body, 'action': 'settle', 'source_digest': preview['source_digest'],
                    'reason': '本次演示员工期末工时结清'}
        confirmed = ok(await sample.a.post(rule_url + '/period-confirm', json=decision))
        assert confirmed['salary_minutes'] == preview['expected_salary_minutes']
        assert confirmed['salary_included'] is False
        calculated = ok(await sample.retrial(0))
        assert calculated['task_id'] == task_id
        original = await _lock(sample, task_id)
        assert original.comprehensive_hours_basis == {
            'version': 1, 'salary_minutes': confirmed['salary_minutes'],
            'item_code': ITEM_CODE, 'formula': FORMULA,
            'sources': [{'id': confirmed['id'], 'minutes': confirmed['salary_minutes'],
                         'digest': confirmed['source_digest']}],
        }
        [settlement] = await settlements(sample)
        assert settlement['id'] == confirmed['id'] and settlement['salary_detail_id'] == original.id
        yield sample, original, f'/api/v1/payroll/tasks/{task_id}/reopen', rule_url, decision
    finally:
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid)
            await remove_synthetic_history(db, sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))
            if rule_id is not None:
                await db.execute(delete(Settlement).where(Settlement.rule_id == rule_id,
                                                          Settlement.employee_id == sample.eid))
                await db.execute(delete(ComprehensiveHoursRule).where(ComprehensiveHoursRule.id == rule_id))


async def settlements(sample):
    async with sample.factory() as db:
        result = await db.execute(select(Settlement.__table__).where(
            Settlement.employee_id == sample.eid,
        ).order_by(Settlement.id))
        return [dict(row) for row in result.mappings()]


async def read_state(sample, original, revision_id):
    async with sample.factory() as db:
        trials = (await db.execute(select(PayrollReopenTrial.__table__).where(
            PayrollReopenTrial.revision_id == revision_id,
        ).order_by(PayrollReopenTrial.id))).all()
    return dict(payroll=await protected_rows(sample), records=await relock_storage(sample, original.task_id),
                trials=trials, settlements=await settlements(sample))


async def pending_and_saved(reader, base, trial_url, employee_id):
    pending = ok(await reader.post(base + '/preview', json={'employee_ids': [employee_id]}))
    saved = ok(await reader.get(trial_url + '/saved', params={'employee_id': employee_id}))
    return pending, saved


async def fresh_admin(sample, writer):
    reader, login = await sample.login(is_admin=True)
    assert login.status_code == 200, login.text
    assert reader.cookies['session_id'] != writer.cookies['session_id']
    return reader


@pytest.mark.asyncio
async def test_relock_transfers_one_settlement_and_rolls_back_if_posting_cannot_commit(locked_hours, monkeypatch):
    sample, original, base, rule_url, decision = locked_hours
    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    revision = await register(writer, base, sample.eid, 'reopen-hours')
    trial_url = f"{base}/revisions/{revision['id']}/trial"
    await save_salary(sample, 1, '17400')
    saved = await save_trial(writer, trial_url, sample.eid, 'save-hours')
    before = await read_state(sample, original, revision['id'])
    pending_before = await pending_and_saved(sample.b, base, trial_url, sample.eid)
    old_url = f'/api/v1/payroll/details/{original.id}'
    old_payroll = ok(await sample.b.get(old_url))
    [original_settlement] = before['settlements']
    [trial] = before['trials']
    proof = original.comprehensive_hours_basis
    assert trial.snapshot['calculation']['comprehensive_hours'] == proof
    assert Decimal(trial.snapshot['calculation']['fields']['comprehensive_overtime_minutes']) == proof['salary_minutes']
    [old_item] = [row for row in before['payroll'][2] if row.detail_id == original.id and row.item_code == ITEM_CODE]
    [revised_item] = [row for row in saved['items'] if row['name'] == ITEM_NAME]
    hours = Decimal(proof['salary_minutes']) / 60
    old_amount = (hours * 50).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    new_amount = (hours * 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    assert old_item.amount == old_amount
    assert Decimal(revised_item['amount']) == new_amount
    assert Decimal(saved['proposed']['gross_pay']) == original.gross_pay + 8700 + new_amount - old_amount

    lock_url = trial_url + '/lock'
    payload = lock_request(saved, 'lock-hours')
    relock = payroll_relock.relock

    async def fail_after_posting(db, *args, **kwargs):
        receipt = await relock(db, *args, **kwargs)
        replacement_id = receipt['replacement_detail_id']
        binding = await db.scalar(select(Settlement.salary_detail_id).where(Settlement.id == original_settlement['id']))
        assert binding == replacement_id != original.id
        current = await db.scalar(select(PayrollCurrentDetail.detail_id).where(
            PayrollCurrentDetail.task_id == original.task_id, PayrollCurrentDetail.employee_id == sample.eid,
        ))
        assert current == replacement_id
        generation = await db.scalar(select(PayrollTaxGeneration).where(
            PayrollTaxGeneration.cause_revision_id == revision['id'],
        ))
        assert generation.cause_detail_id == replacement_id
        raise ApiError('PAYROLL_RELOCK_CHANGED', '合成检查在结清归属和个税已写入后中断提交。', 409)

    with monkeypatch.context() as patch:
        patch.setattr(payroll_relock, 'relock', fail_after_posting)
        failed = await writer.post(lock_url, json=payload)
        assert failed.status_code == 409, failed.text
        assert '已写入后中断提交' in failed.json()['message']
    reader = await fresh_admin(sample, writer)
    assert await read_receipt(reader, lock_url, sample.eid) is None
    assert await pending_and_saved(reader, base, trial_url, sample.eid) == pending_before
    assert ok(await reader.get(old_url)) == old_payroll
    assert await read_state(sample, original, revision['id']) == before

    receipt = ok(await writer.post(lock_url, json=payload))
    replacement_id = receipt['replacement_detail_id']
    assert receipt['original_detail_id'] == original.id and replacement_id != original.id
    assert await read_receipt(reader, lock_url, sample.eid) == receipt
    [current] = ok(await reader.get(f'/api/v1/payroll/tasks/{original.task_id}/details'))['items']
    assert (current['id'], current['status']) == (replacement_id, 'locked')
    assert ok(await reader.get(old_url)) == old_payroll

    after = await read_state(sample, original, revision['id'])
    assert after['settlements'] == [{**original_settlement, 'salary_detail_id': replacement_id}]
    assert after['trials'] == before['trials']
    tasks, details, items, ledgers = after['payroll']
    assert tasks == before['payroll'][0]
    assert [row for row in details if row.id != replacement_id] == before['payroll'][1]
    assert [row for row in items if row.detail_id != replacement_id] == before['payroll'][2]
    [replacement] = [row for row in details if row.id == replacement_id]
    assert (replacement.comprehensive_hours_basis, replacement.original_detail_id, replacement.revision_no) == (
        proof, original.id, original.revision_no + 1,
    )
    assert (replacement.gross_pay, replacement.tax, replacement.net_pay) == tuple(
        Decimal(saved['proposed'][key]) for key in ('gross_pay', 'tax', 'net_pay')
    )
    [new_item] = [row for row in items if row.detail_id == replacement_id and row.item_code == ITEM_CODE]
    assert (new_item.amount, new_item.formula_used, new_item.item_type) == (new_amount, FORMULA, 'income')
    [old_ledger], [new_ledger] = before['payroll'][3], ledgers
    assert new_ledger.version == old_ledger.version + 1 and new_ledger.months_paid == old_ledger.months_paid
    assert new_ledger.cumulative_income - old_ledger.cumulative_income == replacement.gross_pay - original.gross_pay
    assert new_ledger.cumulative_tax_paid - old_ledger.cumulative_tax_paid == replacement.tax - original.tax
    assert after['records']['generations'][:-1] == before['records']['generations']
    assert after['records']['generations'][-1].cause_detail_id == replacement_id

    confirmation = ok(await reader.get(rule_url + '/period-confirmation',
                                       params={'employee_id': sample.eid, 'month': PERIOD}))
    assert confirmation['id'] == original_settlement['id'] and confirmation['salary_included']
    assert ok(await sample.a.post(rule_url + '/period-confirm', json=decision)) == confirmation
    assert ok(await writer.post(lock_url, json=payload)) == receipt
    assert await read_state(sample, original, revision['id']) == after


async def disturb_synthetic_settlement(sample, original, issue):
    """只对当前合成工资夹具模拟结清资料异常。"""
    [proof] = original.comprehensive_hours_basis['sources']
    async with sample.factory.begin() as db:
        database = await db.scalar(text('SELECT current_database()'))
        employee = await db.get(Employee, sample.eid)
        assert database.startswith(('isolated', 'hs02_'))
        assert employee.employee_no.startswith('PT-') and employee.name == '工资事务合成员工'
        source = await db.get(Settlement, proof['id'])
        assert (source.employee_id, source.salary_month, source.salary_detail_id) == (
            sample.eid, PERIOD, original.id,
        )
        if issue == 'changed-minutes':
            source.salary_minutes += 60
        elif issue == 'changed-digest':
            source.source_digest = '0' * 64
        elif issue == 'duplicated-compensation':
            source.comp_credit_minutes += 60
        elif issue == 'missing-settlement':
            await db.delete(source)
        elif issue == 'unlinked':
            source.salary_detail_id = None
        else:
            assert issue == 'linked-elsewhere'
            other_detail = await db.scalar(select(PayrollDetail.id).where(
                PayrollDetail.task_id == sample.tids[1], PayrollDetail.employee_id == sample.eid,
                PayrollDetail.period == PERIOD, PayrollDetail.status == 'draft',
            ))
            assert other_detail is not None and other_detail != original.id
            source.salary_detail_id = other_detail


@pytest.mark.asyncio
@pytest.mark.parametrize('issue', ['changed-minutes', 'changed-digest', 'duplicated-compensation',
                                   'missing-settlement', 'unlinked', 'linked-elsewhere'])
async def test_reopen_refuses_inconsistent_confirmed_hours_and_keeps_payroll_and_pending(locked_hours, issue):
    sample, original, base, _, _ = locked_hours
    writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    revision = await register(writer, base, sample.eid, 'reopen-inconsistent-hours')
    trial_url = f"{base}/revisions/{revision['id']}/trial"
    lock_url = trial_url + '/lock'
    await save_salary(sample, 1, '17400')
    saved = await save_trial(writer, trial_url, sample.eid, 'save-before-hours-change')
    old_url = f'/api/v1/payroll/details/{original.id}'
    old_payroll = ok(await sample.b.get(old_url))
    pending_before = await pending_and_saved(sample.b, base, trial_url, sample.eid)
    before = await read_state(sample, original, revision['id'])
    await disturb_synthetic_settlement(sample, original, issue)
    sources_after_fault = await settlements(sample)
    assert sources_after_fault != before['settlements']

    selected = {'employee_id': sample.eid}
    for url, request_body in (
        (trial_url, selected),
        (trial_url + '/save', {**selected, 'calculation_ref': saved['calculation_ref'],
                              'request_key': 'save-after-hours-change'}),
        (lock_url, lock_request(saved, 'lock-after-hours-change')),
    ):
        refused = await writer.post(url, json=request_body)
        assert refused.status_code == 409, refused.text
        assert refused.json()['code'] == 'PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW', refused.text
        reader = await fresh_admin(sample, writer)
        pending, draft = await pending_and_saved(reader, base, trial_url, sample.eid)
        assert (pending, draft) == pending_before
        [target] = pending['items']
        assert target['detail_id'] == original.id and target['can_register'] is False
        assert [(row['id'], row['status']) for row in target['revisions']] == [(revision['id'], 'pending_review')]
        assert await read_receipt(reader, lock_url, sample.eid) is None
        assert ok(await reader.get(old_url)) == old_payroll
        assert await read_state(sample, original, revision['id']) == {**before, 'settlements': sources_after_fault}
