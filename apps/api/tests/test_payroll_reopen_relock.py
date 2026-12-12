"""在服务器隔离库核对单人重开后的重新锁定和原工资保护。"""

from datetime import datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.models.hr import SalaryProfile
from app.models.payroll import PayrollCurrentDetail, PayrollDetail, PayrollMonthStart, PayslipIssue, TaxLedger
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.models.payroll_tax_generation import PayrollTaxGeneration
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401
from tests.test_sick_leave_payroll_role_scope import another_department_account


TRIAL_GRANTS = ['payroll:read', 'payroll:reopen', 'payroll:calculate']
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}


def ledger_ids(employee_id):
    return select(TaxLedger.id).where(TaxLedger.employee_id == employee_id)


async def remove_synthetic_history(db, employee_id):
    """仅在独立测试库清理本例的演示员工，处理期间其他连接不能写入。"""
    from app.models.system import Employee

    database = await db.scalar(text('SELECT current_database()'))
    person = await db.get(Employee, employee_id)
    if (not database.startswith(('isolated', 'hs02_')) or not person.employee_no.startswith('PT-')
            or person.name != '工资事务合成员工'):
        raise RuntimeError('不是本次工资测试创建的演示员工，已停止清理。')
    await db.execute(text('LOCK TABLE payroll_tax_generation IN ACCESS EXCLUSIVE MODE'))
    # 三步使用同一事务，出错后整体回滚，其他连接始终看不到中间状态。
    await db.execute(text('ALTER TABLE payroll_tax_generation DISABLE TRIGGER preserve_payroll_tax_rows'))
    await db.execute(delete(PayrollTaxGeneration).where(
        PayrollTaxGeneration.ledger_id.in_(ledger_ids(employee_id)),
    ))
    await db.execute(text('ALTER TABLE payroll_tax_generation ENABLE TRIGGER preserve_payroll_tax_rows'))


@pytest_asyncio.fixture
async def relock_case(payroll_transactions):
    sample = payroll_transactions
    task_id = sample.tids[0]
    try:
        original = await _lock(sample, task_id)
        yield sample, original, f'/api/v1/payroll/tasks/{task_id}/reopen'
    finally:
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid)
            await remove_synthetic_history(db, sample.eid)
            # 修订的 saved_trial_id 会在事务提交时核对，先删除试算，再删除修订。
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))


async def register(client, base, employee_id, key):
    response = await client.post(base + '/revisions', json={
        'employee_id': employee_id, 'reason': '核对合成月薪标准', 'request_key': key,
    })
    assert response.status_code == 201, response.text
    entry = response.json()
    assert entry['status'] == 'pending_review'
    return entry


async def change_salary(sample, monthly_salary):
    async with sample.factory.begin() as db:
        row = await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id == sample.eid))
        row.monthly_salary = Decimal(monthly_salary)


async def save_trial(client, trial_url, employee_id, key):
    selected = {'employee_id': employee_id}
    preview = await client.post(trial_url, json=selected)
    assert preview.status_code == 200, preview.text
    saved = await client.post(trial_url + '/save', json={
        **selected, 'calculation_ref': preview.json()['calculation_ref'], 'request_key': key,
    })
    assert saved.status_code == 201, saved.text
    return saved.json()


def lock_request(saved, key):
    return dict(employee_id=saved['employee_id'], saved_trial_id=saved['saved_trial']['id'],
                calculation_ref=saved['calculation_ref'], request_key=key)


async def read_receipt(client, lock_url, employee_id):
    response = await client.get(lock_url, params={'employee_id': employee_id})
    assert response.status_code == 200, response.text
    return response.json()


async def relock_storage(sample, task_id):
    async with sample.factory() as db:
        queries = dict(
            current=select(PayrollCurrentDetail.detail_id).where(
                PayrollCurrentDetail.employee_id == sample.eid,
            ).order_by(PayrollCurrentDetail.task_id),
            revisions=select(PayrollReopenRevision.__table__).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid)
            .order_by(PayrollReopenRevision.id),
            payslips=select(PayslipIssue.__table__).where(
                PayslipIssue.employee_id == sample.eid,
            ).order_by(PayslipIssue.id),
            generations=select(PayrollTaxGeneration.__table__).where(
                PayrollTaxGeneration.ledger_id.in_(ledger_ids(sample.eid)),
            ).order_by(PayrollTaxGeneration.ledger_version),
        )
        return {name: (await db.execute(query)).all() for name, query in queries.items()}


@pytest.mark.asyncio
async def test_relock_keeps_original_payroll_and_payslip_and_posts_tax_once(relock_case):
    sample, original, base = relock_case
    issue = await sample.a.post(f'/api/v1/payroll/details/{original.id}/payslip')
    assert issue.status_code == 201, issue.text
    payslip_url = f'/api/v1/payroll/my/payslips/{original.id}'
    async with another_department_account(sample, employee_id=sample.eid, permissions=['portal:access']) as login:
        employee = await login()
        acknowledged = await employee.post(payslip_url + '/acknowledge')
        assert acknowledged.status_code == 200, acknowledged.text
        issued = await employee.get(payslip_url)
        assert issued.status_code == 200, issued.text
        original_payslip = issued.json()
        assert original_payslip['acknowledged'] and original_payslip['payslip_id'] == issue.json()['payslip_id']

        writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
        identity = (await writer.get('/api/v1/auth/me')).json()
        assert identity['is_super'] is False and identity['user_id'] == sample.uid
        registered = await register(writer, base, sample.eid, 'request-relock')
        assert registered['original_detail_id'] == original.id
        trial_url = f'{base}/revisions/{registered["id"]}/trial'
        lock_url = trial_url + '/lock'
        await change_salary(sample, '110000')
        saved = await save_trial(writer, trial_url, sample.eid, 'save-relock')
        assert await read_receipt(sample.b, lock_url, sample.eid) is None
        before = await protected_rows(sample)
        storage_before = await relock_storage(sample, original.task_id)

        payload = lock_request(saved, 'lock-once')
        locked = await writer.post(lock_url, json=payload)
        assert locked.status_code == 200, locked.text
        receipt = locked.json()
        replacement_id = receipt['replacement_detail_id']
        assert replacement_id > 0 and replacement_id != original.id
        assert {key: receipt[key] for key in (
            'status', 'revision_id', 'original_detail_id', 'employee_id', 'period', 'saved_trial_id',
            'calculation_ref', 'payment_status', 'locked_by',
        )} == dict(status='locked', revision_id=registered['id'], original_detail_id=original.id,
                   employee_id=sample.eid, period=original.period, saved_trial_id=saved['saved_trial']['id'],
                   calculation_ref=saved['calculation_ref'], payment_status='unconfirmed',
                   locked_by=identity['username'])
        assert isinstance(receipt['net_difference'], str) and Decimal(receipt['net_difference']) == 9000
        assert datetime.fromisoformat(receipt['locked_at']).tzinfo is not None

        reader, logged = await sample.login(is_admin=True)
        assert logged.status_code == 200, logged.text
        assert reader.cookies['session_id'] != writer.cookies['session_id']
        assert await read_receipt(reader, lock_url, sample.eid) == receipt
        read_task = await reader.get(f'/api/v1/payroll/tasks/{original.task_id}/details')
        assert read_task.status_code == 200, read_task.text
        [shown] = read_task.json()['items']
        assert (shown['id'], shown['employee_id'], shown['status']) == (replacement_id, sample.eid, 'locked')
        assert Decimal(shown['gross_pay']) == 110000 and Decimal(shown['tax']) == original.tax + 1000
        assert Decimal(shown['net_pay']) == original.net_pay + 9000 and shown['payslip_issued'] is False
        assert {(item['name'], item['item_type']): Decimal(item['amount']) for item in shown['items']} == {
            ('核对应发工资', 'income'): Decimal('110000'), ('个人社保公积金', 'deduction'): Decimal('600'),
        }
        employee_reader = await login()
        assert employee_reader.cookies['session_id'] != employee.cookies['session_id']
        kept = await employee_reader.get(payslip_url)
        assert kept.status_code == 200 and kept.json() == original_payslip
        listed = await employee_reader.get('/api/v1/payroll/my/payslips')
        assert listed.status_code == 200 and [row['detail_id'] for row in listed.json()] == [original.id]

        after = await protected_rows(sample)
        assert after[0] == before[0]
        assert [row for row in after[1] if row.id != replacement_id] == before[1]
        assert [row for row in after[2] if row.detail_id != replacement_id] == before[2]
        [replacement] = [row for row in after[1] if row.id == replacement_id]
        assert (replacement.task_id, replacement.original_detail_id, replacement.revision_no) == (
            original.task_id, original.id, original.revision_no + 1,
        )
        assert replacement.tax == original.tax + 1000 and replacement.net_pay == original.net_pay + 9000
        assert replacement.locked_at == datetime.fromisoformat(receipt['locked_at'])
        [ledger_before], [ledger_after] = before[3], after[3]
        assert ledger_after.id == ledger_before.id and ledger_after.version == ledger_before.version + 1
        assert ledger_after.months_paid == ledger_before.months_paid
        assert ledger_after.cumulative_income == ledger_before.cumulative_income + 10000
        assert ledger_after.cumulative_tax_paid == ledger_before.cumulative_tax_paid + 1000
        storage_after = await relock_storage(sample, original.task_id)
        assert storage_after['current'] == [
            (replacement_id if detail_id == original.id else detail_id,) for detail_id, in storage_before['current']
        ]
        assert storage_after['payslips'] == storage_before['payslips']
        assert storage_after['generations'][:-1] == storage_before['generations']
        generation = storage_after['generations'][-1]
        assert (generation.ledger_version, generation.cause_revision_id) == (ledger_after.version, registered['id'])
        [month] = generation.snapshot['entries']
        assert (month['period'], month['effective_detail_id']) == (original.period, replacement_id)
        [closed] = storage_after['revisions']
        assert (closed.review_status, closed.replacement_detail_id, closed.saved_trial_id) == (
            'locked', replacement_id, saved['saved_trial']['id'],
        )

        retry = await writer.post(lock_url, json=payload)
        assert retry.status_code == 200 and retry.json() == receipt
        conflicting = await writer.post(lock_url, json={**payload, 'calculation_ref': '0' * 64})
        assert conflicting.status_code == 409, conflicting.text
        assert await protected_rows(sample) == after
        assert await relock_storage(sample, original.task_id) == storage_after

        preview = await reader.post(base + '/preview', json={'employee_ids': [sample.eid]})
        assert preview.status_code == 200, preview.text
        [target] = preview.json()['items']
        assert target['detail_id'] == replacement_id and target['can_register'] is True
        assert target['previous_locks'] == [receipt]
        next_revision = await register(writer, base, sample.eid, 'request-relock-again')
        assert next_revision['id'] != registered['id'] and next_revision['original_detail_id'] == replacement_id
        assert await read_receipt(reader, lock_url, sample.eid) == receipt
        assert await protected_rows(sample) == after


@pytest.mark.asyncio
async def test_relock_checks_permissions_latest_saved_trial_and_current_sources(relock_case):
    sample, original, base = relock_case
    registered = await register(sample.a, base, sample.eid, 'request-checks')
    trial_url = f'{base}/revisions/{registered["id"]}/trial'
    lock_url = trial_url + '/lock'
    older = await save_trial(sample.a, trial_url, sample.eid, 'older')
    newer = await save_trial(sample.a, trial_url, sample.eid, 'newer')
    assert older['calculation_ref'] == newer['calculation_ref']
    assert older['saved_trial']['id'] != newer['saved_trial']['id']
    latest = lock_request(newer, 'latest')
    before = await protected_rows(sample)
    storage_before = await relock_storage(sample, original.task_id)

    for permissions in (TRIAL_GRANTS, ['payroll:read', 'payroll:reopen', 'payroll:lock']):
        specialist = await role_login(sample, permissions, VISIBLE)
        denied = await specialist.post(lock_url, json=latest)
        assert denied.status_code == 403, denied.text
    stale = await sample.a.post(lock_url, json=lock_request(older, 'older'))
    assert stale.status_code == 409, stale.text
    await change_salary(sample, '115000')
    changed = await sample.a.post(lock_url, json=latest)
    assert changed.status_code == 409, changed.text
    assert await read_receipt(sample.b, lock_url, sample.eid) is None
    assert await protected_rows(sample) == before
    assert await relock_storage(sample, original.task_id) == storage_before


@pytest.mark.asyncio
async def test_relock_rechecks_durable_next_month_trial_marker(relock_case):
    sample, original, base = relock_case
    registered = await register(sample.a, base, sample.eid, 'request-before-december')
    trial_url = f'{base}/revisions/{registered["id"]}/trial'
    lock_url = trial_url + '/lock'
    saved = await save_trial(sample.a, trial_url, sample.eid, 'save-before-december')
    # 正常下月试算会先查待办。这里构造已成功试算的持久记录，单独验证锁定入口也会查。
    async with sample.factory.begin() as db:
        db.add(PayrollMonthStart(employee_id=sample.eid, period='2026-12'))
    before = await protected_rows(sample)
    storage_before = await relock_storage(sample, original.task_id)

    denied = await sample.a.post(lock_url, json=lock_request(saved, 'lock-after-december'))
    assert denied.status_code == 409, denied.text
    preview = await sample.b.post(base + '/preview', json={'employee_ids': [sample.eid]})
    assert preview.status_code == 200, preview.text
    [target] = preview.json()['items']
    assert (target['detail_id'], target['status'], target['can_register']) == (original.id, 'next_month_started', False)
    assert target['previous_locks'] == []
    assert await protected_rows(sample) == before
    assert await relock_storage(sample, original.task_id) == storage_before


@pytest.mark.asyncio
async def test_relock_gap_and_later_insert_keep_locked_march_and_chain_actual_balances(payroll_transactions):
    from app.models.insurance import SiPolicyRate, EmployeeInsurance
    from tests.test_payroll_reopen_tax import _trial_period
    s = payroll_transactions
    async with s.factory.begin() as db:
        policy_id = await db.scalar(select(EmployeeInsurance.policy_id).where(EmployeeInsurance.employee_id == s.eid))
        for rate in await db.scalars(select(SiPolicyRate).where(SiPolicyRate.policy_id == policy_id)):
            rate.employee_rate = 0
    await change_salary(s, '10000')
    january = await _lock(s, await _trial_period(s, '2027-01'))
    await change_salary(s, '40000')
    march = await _lock(s, await _trial_period(s, '2027-03'))
    assert (january.tax, march.tax) == (150, 900)
    base = f'/api/v1/payroll/tasks/{january.task_id}/reopen'
    try:
        # 首次修改后继续重开同月，不能再次从旧一月的累计开始扣。
        for seq, salary, tax, cumulative in [(1, '13000', 240, 1280), (2, '14000', 270, 1380)]:
            await change_salary(s, salary)
            revision = await register(s.a, base, s.eid, f'jan-{seq}')
            url = f"{base}/revisions/{revision['id']}/trial"
            saved = await save_trial(s.a, url, s.eid, f'jan-save-{seq}')
            assert saved['later_tax_review_required'] and Decimal(saved['proposed']['tax']) == tax
            response = await s.a.post(url + '/lock', json=lock_request(saved, f'jan-lock-{seq}'))
            assert response.status_code == 200, response.text
            async with s.factory() as db:
                ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == s.eid, TaxLedger.tax_year == 2027))
                assert ledger.cumulative_income == Decimal(salary) + 40000 and ledger.months_paid == 3
                assert ledger.cumulative_tax_paid == cumulative
                assert (await db.get(PayrollDetail, march.id)).tax_snapshot == march.tax_snapshot
        await change_salary(s, '12000')
        february = await _lock(s, await _trial_period(s, '2027-02'))
        assert Decimal(february.tax_snapshot['opening']['cumulative_income']) == 14000
        assert february.tax == 210
        async with s.factory() as db:
            ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == s.eid, TaxLedger.tax_year == 2027))
            assert (ledger.months_paid, ledger.cumulative_income, ledger.cumulative_tax_paid) == (3, 66000, 2580)
            generation = await db.scalar(select(PayrollTaxGeneration).where(
                PayrollTaxGeneration.ledger_id == ledger.id, PayrollTaxGeneration.ledger_version == ledger.version))
            assert [(e['period'], Decimal(e['tax'])) for e in generation.snapshot['entries']] == [
                ('2027-01', 270), ('2027-02', 210), ('2027-03', 2100)]
            assert (await db.get(PayrollDetail, march.id)).tax == 900
            assert (await db.get(PayrollDetail, january.id)).tax == 150
        await change_salary(s, '10000')
        april = await _lock(s, await _trial_period(s, '2027-04'))
        assert Decimal(april.tax_snapshot['opening']['cumulative_tax_paid']) == 2580 and april.tax == 500
    finally:
        async with s.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == january.task_id, PayrollDetail.employee_id == s.eid)
            await remove_synthetic_history(db, s.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))


@pytest.mark.asyncio
async def test_relock_failure_after_tax_persists_nothing_and_same_request_can_retry(relock_case, monkeypatch):
    from app.services import payroll_relock
    from app.services.payroll_tax_settlement import TaxSettlementError
    s, original, base = relock_case
    revision = await register(s.a, base, s.eid, 'rollback')
    await change_salary(s, '110000')
    url = f"{base}/revisions/{revision['id']}/trial"
    payload = lock_request(await save_trial(s.a, url, s.eid, 'save'), 'lock')
    before, storage = await protected_rows(s), await relock_storage(s, original.task_id)
    apply = payroll_relock.apply_tax_generation

    async def fail_after_posting(*args, **kwargs):
        await apply(*args, **kwargs)
        raise TaxSettlementError('合成用例在保存个税后中断')

    with monkeypatch.context() as patch:
        patch.setattr(payroll_relock, 'apply_tax_generation', fail_after_posting)
        refused = await s.a.post(url + '/lock', json=payload)
        assert refused.status_code == 409 and '合成用例' in refused.text
    assert await protected_rows(s) == before
    assert await relock_storage(s, original.task_id) == storage
    assert await read_receipt(s.b, url + '/lock', s.eid) is None
    retry = await s.a.post(url + '/lock', json=payload)
    assert retry.status_code == 200, retry.text
    assert await read_receipt(s.b, url + '/lock', s.eid) == retry.json()

@pytest.mark.asyncio
async def test_lock_receipt_and_preview_obey_same_permissions_and_department(relock_case):
    from uuid import uuid4
    from app.models.system import Department, Employee

    sample, original, base = relock_case
    selected = {'employee_id': sample.eid}
    selection = {'employee_ids': [sample.eid]}
    grants = [*TRIAL_GRANTS, 'payroll:lock']
    revision = await register(sample.a, base, sample.eid, 'receipt-scope')
    trial = f'{base}/revisions/{revision["id"]}/trial'
    url = trial + '/lock'
    await change_salary(sample, '110000')
    saved = await save_trial(sample.a, trial, sample.eid, 'receipt-scope-save')
    payload = lock_request(saved, 'scope-lock')
    before = await protected_rows(sample)
    storage = await relock_storage(sample, original.task_id)

    tag = 'OTHER-' + uuid4().hex[:12]
    async with sample.factory.begin() as db:
        department = Department(code=tag, name='工资权限对照部门')
        db.add(department)
        await db.flush()
        outsider = Employee(employee_no=tag, name='对照部门薪资专员', department_id=department.id, status='active')
        db.add(outsider)
        await db.flush()
        person_id, department_id = outsider.id, department.id
    try:
        async with another_department_account(sample, employee_id=person_id, permissions=grants) as login:
            other = await login()
            assert (await other.post(url, json=payload)).status_code == 404
            assert (await other.get(url, params=selected)).status_code == 404
            assert (await other.post(trial, json=selected)).status_code == 404
            assert (await other.get(trial + '/saved', params=selected)).status_code == 404
            assert (await other.post(trial + '/save', json={
                **selected, 'request_key': 'outside', 'calculation_ref': saved['calculation_ref'],
            })).status_code == 404
            assert await protected_rows(sample) == before
            assert await relock_storage(sample, original.task_id) == storage
            assert await read_receipt(sample.b, url, sample.eid) is None

            writer = await role_login(sample, grants, VISIBLE)
            result = await writer.post(url, json=payload)
            assert result.status_code == 200, result.text
            receipt = result.json()
            assert await read_receipt(writer, url, sample.eid) == receipt
            assert Decimal(receipt['net_difference']) == 9000
            after = await protected_rows(sample)
            locked = await relock_storage(sample, original.task_id)
            assert (await other.get(url, params=selected)).status_code == 404
            assert (await other.post(url, json=payload)).status_code == 404
            foreign = await other.post(base + '/preview', json=selection)
            assert foreign.status_code == 200 and foreign.json() == {'items': []}

            for missing in ('payroll:lock', 'payroll:calculate', 'payroll:read', 'payroll:reopen', 'amount'):
                user = await role_login(sample, [p for p in grants if p != missing],
                                        {} if missing == 'amount' else VISIBLE)
                assert (await user.get(url, params=selected)).status_code == 403
                assert (await user.post(url, json=payload)).status_code == 403
                preview = await user.post(base + '/preview', json=selection)
                if missing in ('payroll:calculate', 'payroll:lock'):
                    assert preview.status_code == 200, preview.text
                    [target] = preview.json()['items']
                    assert target['previous_locks'] == [] and target['detail_id'] == receipt['replacement_detail_id']
                    assert 'net_difference' not in preview.text and 'calculation_ref' not in preview.text
                else:
                    assert preview.status_code == 403

            observer, logged = await sample.login(is_admin=True)
            assert logged.status_code == 200 and observer.cookies['session_id'] != writer.cookies['session_id']
            assert await read_receipt(observer, url, sample.eid) == receipt
            reread = await observer.post(base + '/preview', json=selection)
            assert reread.status_code == 200 and reread.json()['items'][0]['previous_locks'] == [receipt]
            assert await protected_rows(sample) == after
            assert await relock_storage(sample, original.task_id) == locked
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(Employee).where(Employee.id == person_id))
            await db.execute(delete(Department).where(Department.id == department_id))


@pytest.mark.asyncio
@pytest.mark.parametrize('evidence', ['amount', 'zero', 'other_employee'])
async def test_reopen_without_current_sick_leave_checks_old_adoption_before_lock(relock_case, evidence):
    import json
    from app.models.payroll import PayrollDetailItem, PayrollTask
    from app.services.sick_leave_payroll_flow import ADOPTED_REVIEWS

    sample, original, base = relock_case
    selected = {'employee_id': sample.eid}
    revision = await register(sample.a, base, sample.eid, 'old-sick')
    trial = f'{base}/revisions/{revision["id"]}/trial'
    saved = await save_trial(sample.a, trial, sample.eid, 'old-sick-save')
    async with sample.factory.begin() as db:
        if evidence == 'amount':
            db.add(PayrollDetailItem(detail_id=original.id, item_code='SICKPAY', item_name='病假工资差额',
                                     amount=Decimal('-5'), item_type='income', formula_used=' sick_leave_adjustment '))
        else:
            task = await db.get(PayrollTask, original.task_id)
            snapshot = json.loads(task.rule_snapshot or '{}')
            detail_id = original.id if evidence == 'zero' else original.id + 500
            task.rule_snapshot = json.dumps({**snapshot, ADOPTED_REVIEWS: {str(detail_id): 123}})
    before = await protected_rows(sample)
    storage = await relock_storage(sample, original.task_id)
    response = await sample.a.post(trial, json=selected)
    if evidence == 'other_employee':
        assert response.status_code == 200, response.text
    else:
        refused = await sample.a.post(trial + '/lock', json=lock_request(saved, 'old-sick-lock'))
        for checked in (response, refused):
            assert checked.status_code == 409, checked.text
            assert checked.json()['code'] == 'PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW'
            assert '病假' in checked.json()['message']
    observer, login = await sample.login(is_admin=True)
    assert login.status_code == 200 and observer.cookies['session_id'] != sample.a.cookies['session_id']
    assert await read_receipt(observer, trial + '/lock', sample.eid) is None
    current = await observer.get(trial + '/saved', params=selected)
    assert current.status_code == 200 and current.json() == saved
    assert await protected_rows(sample) == before
    assert await relock_storage(sample, original.task_id) == storage

@pytest.mark.asyncio
async def test_relock_preserves_bank_export_lines_and_only_authorized_roles_see_count(relock_case, monkeypatch):
    from secrets import token_urlsafe
    from pydantic import SecretStr
    from app.core.config import get_settings
    from app.models.payroll_bank import PayrollBankAccount, PayrollBankExport, PayrollBankExportLine
    from tests.test_payroll_bank_exports import EXPORT, FULL, form, path, workbook

    sample, original, base = relock_case
    monkeypatch.setattr(get_settings(), 'PAYROLL_BANK_KEY', SecretStr(token_urlsafe(48)))
    exports = f'/api/v1/payroll/tasks/{original.task_id}/bank-exports'
    number = '000000046503300'
    selected = {'employee_id': sample.eid}
    try:
        created = await sample.a.put(path(sample.eid), json=form(number))
        assert created.status_code == 200, created.text
        version = created.json()['account']['version_id']
        [row] = workbook(await sample.a.post(exports))
        assert row[1] == number and Decimal(str(row[2])) == original.net_pay
        history = await sample.b.get(exports)
        assert history.status_code == 200
        [record] = history.json()['items']
        lines = f'{exports}/{record["id"]}/lines'
        original_lines = await sample.b.get(lines)
        assert original_lines.status_code == 200
        [line] = original_lines.json()['items']
        assert (line['detail_id'], line['version_id']) == (original.id, version)
        assert Decimal(line['net_pay']) == original.net_pay and number not in original_lines.text

        revision = await register(sample.a, base, sample.eid, 'bank-original')
        url = f'{base}/revisions/{revision["id"]}/trial'
        await change_salary(sample, '110000')
        saved = await save_trial(sample.a, url, sample.eid, 'bank-save')
        assert saved['original_evidence']['bank_export_count'] == 1
        assert saved['original_evidence']['payment_status'] == 'unconfirmed'
        for permissions, fields, expected in (
            (TRIAL_GRANTS, FULL, None),
            ([*TRIAL_GRANTS, EXPORT], VISIBLE, None),
            ([*TRIAL_GRANTS, EXPORT], FULL, 1),
        ):
            reader = await role_login(sample, permissions, fields)
            preview = await reader.post(url, json=selected)
            draft = await reader.get(url + '/saved', params=selected)
            for view in (preview, draft):
                assert view.status_code == 200, view.text
                assert view.json()['calculation_ref'] == saved['calculation_ref']
                assert view.json()['original_evidence']['bank_export_count'] == expected
                assert view.json()['original_evidence']['payment_status'] == 'unconfirmed'
                assert 'bank_export_lines' not in view.text and number not in view.text
            assert (await reader.get(lines)).status_code == (403 if expected is None else 200)

        locked = await sample.a.post(url + '/lock', json=lock_request(saved, 'relock-bank'))
        assert locked.status_code == 200, locked.text
        assert locked.json()['payment_status'] == 'unconfirmed' and Decimal(locked.json()['net_difference']) == 9000
        rejected = await sample.a.post(exports)
        assert rejected.status_code == 409 and rejected.json()['code'] == 'BANK_PAYROLL_REVISED_TASK'
        observer, login = await sample.login(is_admin=True)
        assert login.status_code == 200 and observer.cookies['session_id'] != sample.a.cookies['session_id']
        assert (await observer.get(exports)).json() == history.json()
        assert (await observer.get(lines)).json() == original_lines.json()
        assert await read_receipt(observer, url + '/lock', sample.eid) == locked.json()
    finally:
        async with sample.factory.begin() as db:
            ids = select(PayrollBankExport.id).where(PayrollBankExport.task_id == original.task_id)
            await db.execute(delete(PayrollBankExportLine).where(PayrollBankExportLine.export_id.in_(ids)))
            await db.execute(delete(PayrollBankExport).where(PayrollBankExport.task_id == original.task_id))
            await db.execute(delete(PayrollBankAccount).where(PayrollBankAccount.employee_id == sample.eid))


@pytest.mark.asyncio
async def test_locked_tax_history_cannot_be_removed_or_emptied(relock_case):
    sample, original, base = relock_case
    request = await register(sample.a, base, sample.eid, 'protect-history')
    trial = f'{base}/revisions/{request["id"]}/trial'
    saved = await save_trial(sample.a, trial, sample.eid, 'protect-save')
    locked = await sample.a.post(trial + '/lock', json=lock_request(saved, 'protect-lock'))
    assert locked.status_code == 200, locked.text
    before = await relock_storage(sample, original.task_id)
    assert len(before['generations']) == 1
    protected = await protected_rows(sample)
    async with sample.factory() as db:
        database = await db.scalar(text('SELECT current_database()'))
        if not database.startswith(('isolated', 'hs02_')):
            raise RuntimeError('只能在独立测试库核对个税历史。')
        for statement in (
            delete(PayrollTaxGeneration).where(PayrollTaxGeneration.id == before['generations'][0].id),
            text('TRUNCATE TABLE payroll_tax_generation'),
        ):
            with pytest.raises(IntegrityError, match='个税记录必须保留') as rejected:
                async with db.begin_nested():
                    await db.execute(statement)
            assert rejected.value.orig.sqlstate == '23514'
        await db.rollback()
    observer, login = await sample.login(is_admin=True)
    assert login.status_code == 200 and observer.cookies['session_id'] != sample.a.cookies['session_id']
    assert await read_receipt(observer, trial + '/lock', sample.eid) == locked.json()
    assert await relock_storage(sample, original.task_id) == before
    assert await protected_rows(sample) == protected


@pytest.mark.asyncio
@pytest.mark.parametrize('revoke', ['lock', 'amount', 'read', 'calculate', 'reopen', 'scope'])
async def test_relock_rechecks_access_after_observed_source_wait(relock_case, revoke):
    from tests.rbac_client import patch_role

    sample, _, _ = relock_case
    grants = [*TRIAL_GRANTS, 'payroll:lock']
    writer = await role_login(sample, grants, VISIBLE)

    async def remove_access():
        if revoke == 'amount':
            updated = {'field_visibility': {}, 'expected_field_visibility': VISIBLE}
        elif revoke == 'scope':
            updated = {'data_scope_type': 'self'}
        else:
            updated = {'permission_codes': [p for p in grants if p != 'payroll:' + revoke]}
        changed = await patch_role(sample.a, sample.rid, updated)
        assert changed.status_code == 200, changed.text

    await _recheck_during_wait(relock_case, writer, remove_access, (401, 403, 404) if revoke == 'scope' else (401, 403))


@pytest.mark.asyncio
@pytest.mark.parametrize('transfer', ['operator', 'employee'])
async def test_relock_rechecks_department_without_invalidating_login(relock_case, transfer):
    from uuid import uuid4
    from app.models.system import Department, Employee

    sample, _, base = relock_case
    tag = 'MOVE-' + uuid4().hex[:12]
    async with sample.factory.begin() as db:
        own = Department(code=tag + '-A', name='调动前部门')
        other = Department(code=tag + '-B', name='调动后部门')
        db.add_all([own, other])
        await db.flush()
        own_id, other_id = own.id, other.id
        operator = Employee(employee_no=tag, name='调动核对薪资专员', department_id=own_id, status='active')
        db.add(operator)
        person = await db.get(Employee, sample.eid)
        old_id, person.department_id = person.department_id, own_id
        await db.flush()
        operator_id = operator.id

    async def transfer_person():
        async with sample.factory.begin() as db:
            target = await db.get(Employee, operator_id if transfer == 'operator' else sample.eid)
            assert target.department_id == own_id
            target.department_id = other_id

    try:
        async with another_department_account(sample, employee_id=operator_id,
                                              permissions=[*TRIAL_GRANTS, 'payroll:lock']) as login:
            writer = await login()
            await _recheck_during_wait(relock_case, writer, transfer_person, (404,))
            assert (await writer.get('/api/v1/auth/me')).status_code == 200
            hidden = await writer.post(base + '/preview', json={'employee_ids': [sample.eid]})
            assert hidden.status_code == 200 and hidden.json() == {'items': []}
    finally:
        async with sample.factory.begin() as db:
            person = await db.get(Employee, sample.eid)
            person.department_id = old_id
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id == operator_id))
            await db.execute(delete(Department).where(Department.id.in_([own_id, other_id])))


async def _recheck_during_wait(relock_case, writer, remove_access, expected):
    import asyncio
    from app.services.attendance_freshness import lock_sources

    sample, original, base = relock_case
    selected = {'employee_id': sample.eid}
    revision = await register(writer, base, sample.eid, 'wait-reopen')
    trial = f'{base}/revisions/{revision["id"]}/trial'
    await change_salary(sample, '110000')
    saved = await save_trial(writer, trial, sample.eid, 'wait-save')
    payload = lock_request(saved, 'wait-lock')
    before = await protected_rows(sample)
    storage = await relock_storage(sample, original.task_id)
    before_preview = await sample.b.post(base + '/preview', json={'employee_ids': [sample.eid]})
    assert before_preview.status_code == 200
    before_draft = await sample.b.get(trial + '/saved', params=selected)
    assert before_draft.status_code == 200 and before_draft.json()['saved_trial'] == saved['saved_trial']

    async def observe_wait(holder_pid, request):
        while not request.done():
            async with sample.factory() as db:
                waiting = await db.scalar(text(
                    "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type='Lock' AND query LIKE '%pg_advisory_xact_lock%' "
                    "AND :holder = ANY(pg_blocking_pids(pid)))"
                ), {'holder': holder_pid})
                if waiting:
                    return
            await asyncio.sleep(.025)
        pytest.fail('未等到工资重新锁定请求进入等待')

    pending = None
    try:
        async with sample.factory.begin() as db:
            await lock_sources(db)
            holder_pid = await db.scalar(text('SELECT pg_backend_pid()'))
            pending = asyncio.create_task(writer.post(trial + '/lock', json=payload))
            await asyncio.wait_for(observe_wait(holder_pid, pending), timeout=20)
            await remove_access()
            assert not pending.done()
        denied = await asyncio.wait_for(pending, timeout=30)
        assert denied.status_code in expected, denied.text
        reader, login = await sample.login(is_admin=True)
        assert login.status_code == 200 and reader.cookies['session_id'] != writer.cookies['session_id']
        assert await read_receipt(reader, trial + '/lock', sample.eid) is None
        viewed = await reader.post(base + '/preview', json={'employee_ids': [sample.eid]})
        assert viewed.status_code == 200
        [target] = viewed.json()['items']
        assert target['detail_id'] == original.id and viewed.json() == before_preview.json()
        assert target['revisions'][0]['id'] == revision['id'] and target['revisions'][0]['status'] == 'pending_review'
        assert (await reader.get(trial + '/saved', params=selected)).json() == before_draft.json()
        assert await protected_rows(sample) == before
        assert await relock_storage(sample, original.task_id) == storage
    finally:
        if pending is not None and not pending.done():
            await asyncio.wait_for(pending, 30)
