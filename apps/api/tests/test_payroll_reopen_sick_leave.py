"""病假工资按人重开，复核最新时段并独立读取旧记录。"""
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.payroll import PayrollDetail
from app.models.sick_leave_payroll_review import SickLeavePayrollReview
from app.services.sick_leave_payroll_flow import load_unsettled_attendance
from tests.sick_reopen_fixture import (
    FIRST, LAST, VISIBLE, accounts, payroll_transactions, sick_payroll, sick_reopen_case,
)
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import TRIAL_GRANTS, lock_request, read_receipt


async def quote(case, url):
    resp = await case.specialist.post(url + '/sick-leave', json={'employee_id': case.sample.eid})
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result['original_detail_id'] == case.original.id
    assert result['period'] == case.original.period and result['employee_id'] == case.sample.eid
    assert case.trial_url(result['revision_id']) == url
    return result['sick_leave']


def submission(case, info):
    return dict(employee_id=case.sample.eid, sick_leave_review=dict(
        quote_ref=info['quote_ref'], confirm_no_days=not info['days'],
        days=[dict(date=row['date'], attendance_ref=row['attendance_ref'], duration_mode=row['duration_mode'],
                   already_paid='10', paid_ref='核定当日基本工资内已含的金额', item_codes=['BASE'])
              for row in info['days']]))


async def save(case, url, body):
    preview = await case.specialist.post(url, json=body)
    assert preview.status_code == 200, preview.text
    saved = await case.specialist.post(url + '/save', json={
        **body, 'request_key': 'save-sick', 'calculation_ref': preview.json()['calculation_ref']})
    assert saved.status_code == 201, saved.text
    assert saved.json()['proposed'] == preview.json()['proposed']
    return saved.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,minutes,delta', [
    ('same', [240], '15'), ('add', [240, 240], '30'), ('correct', [120], '2.50'), ('cancel', [], '0'),
])
async def test_reassess_relock_preserves_original_and_uses_latest_sick_leave(sick_reopen_case, operation, minutes, delta):
    case = sick_reopen_case
    sample = case.sample
    revision = await case.register_reopen()
    url = case.trial_url(revision['id'])
    first = await quote(case, url)
    if operation != 'same':
        await getattr(case, operation + '_sick_leave')()
        stale = await case.specialist.post(url, json=submission(case, first))
        assert stale.status_code == 409, stale.text
    before = await case.stored_state()
    for key in ('original_detail', 'original_task', 'original_reviews', 'original_items', 'ledger', 'current'):
        assert before[key] == case.baseline[key]
    info = await quote(case, url)
    assert info['can_review'] and info['status'] == 'pending'
    assert [day['sick_minutes'] for day in info['days']] == minutes
    assert (await case.specialist.post(url, json={'employee_id':sample.eid})).status_code == 409
    body = submission(case, info)
    if not minutes:
        unconfirmed = {**body, 'sick_leave_review': {**body['sick_leave_review'], 'confirm_no_days':False}}
        assert (await case.specialist.post(url, json=unconfirmed)).status_code == 409
    saved = await save(case, url, body)
    assert Decimal(saved['proposed']['gross_pay']) == Decimal('100000') + Decimal(delta)
    assert await case.stored_state() == before
    lock = lock_request(saved, 'lock-sick')
    response = await case.specialist.post(url + '/lock', json=lock)
    assert response.status_code == 200, response.text
    receipt = response.json()
    replay = await case.specialist.post(url + '/lock', json=lock)
    assert replay.status_code == 200 and replay.json() == receipt
    independent, logged = await sample.login(is_admin=True)
    assert logged.status_code == 200 and independent.cookies['session_id'] != case.specialist.cookies['session_id']
    assert await read_receipt(independent, url + '/lock', sample.eid) == receipt
    current_id = receipt['replacement_detail_id']
    after = await case.stored_state()
    assert after['current'] == [(current_id,)]
    for key in ('original_detail', 'original_task', 'original_reviews', 'original_items', 'approvals', 'effects', 'leaves'):
        assert after[key] == before[key], key
    assert after['ledger'][0].version == before['ledger'][0].version + 1
    assert after['ledger'][0].cumulative_income == Decimal(saved['proposed']['gross_pay'])
    assert after['ledger'][0].cumulative_tax_paid == Decimal(saved['proposed']['tax'])
    old = await independent.get(f'/api/v1/payroll/details/{case.original.id}')
    assert old.status_code == 200 and old.json()['sick_leave'] == case.original_statement['sick_leave']
    new = await independent.get(f'/api/v1/payroll/details/{current_id}')
    assert new.status_code == 200, new.text
    assert Decimal(new.json()['final_net_pay']) == Decimal(saved['proposed']['net_pay'])
    async with sample.factory() as db:
        revision_detail = await db.get(PayrollDetail, current_id)
        assert revision_detail.original_detail_id == case.original.id
        reviews = (await db.scalars(select(SickLeavePayrollReview)
                   .where(SickLeavePayrollReview.detail_id == current_id))).all()
        if minutes:
            [review] = reviews
            adopted = new.json()['sick_leave']
            assert adopted['review']['id'] == review.id != case.initial_review['id']
            assert adopted['quote_ref'] == info['quote_ref']
            assert Decimal(adopted['result']['adjustment']) == Decimal(delta)
            assert [day['sick_minutes'] for day in adopted['days']] == minutes
        else:
            assert not reviews and revision_detail.sick_leave_pay_basis is None and 'sick_leave' not in new.json()
        remaining = await load_unsettled_attendance(db, employee_id=sample.eid, start=FIRST, end=LAST)
        assert not remaining.days
    if operation == 'cancel':
        await case.add_sick_leave(day=case.original_source.day)
        async with sample.factory() as db:
            open_days = await load_unsettled_attendance(db, employee_id=sample.eid, start=FIRST, end=LAST)
            assert [day.sick_minutes for day in open_days.days] == [240]


@pytest.mark.asyncio
async def test_reassessed_sick_leave_changes_after_save_or_permissions_revoked(sick_reopen_case):
    case = sick_reopen_case
    s = case.sample
    url = case.trial_url((await case.register_reopen())['id'])
    body = submission(case, await quote(case, url))
    saved = await save(case, url, body)
    await case.correct_sick_leave()
    before = await case.stored_state()
    blocked = await case.specialist.post(url + '/lock', json=lock_request(saved, 'lock-old'))
    assert blocked.status_code == 409, blocked.text
    no_grant = await role_login(s, [*TRIAL_GRANTS, 'payroll:lock'], VISIBLE)
    assert (await no_grant.post(url + '/sick-leave', json={'employee_id':s.eid})).status_code == 403
    assert (await no_grant.post(url, json=body)).status_code == 403
    assert (await no_grant.post(url + '/save', json={
        **body, 'request_key':'another', 'calculation_ref': saved['calculation_ref']})).status_code == 403
    observer, auth = await s.login(is_admin=True)
    assert auth.status_code == 200
    assert await read_receipt(observer, url + '/lock', s.eid) is None
    current = await observer.get(url + '/saved', params={'employee_id':s.eid})
    # 普通薪资专员无银行资料权限，管理员能看到零次导出。其他内容须逐项相同。
    assert saved['original_evidence']['bank_export_count'] is None
    assert current.status_code == 200 and current.json() == {
        **saved, 'original_evidence': {**saved['original_evidence'], 'bank_export_count': 0},
    }
    limited = await no_grant.get(url + '/saved', params={'employee_id':s.eid})
    assert limited.status_code == 200 and limited.json() == saved
    assert await case.stored_state() == before


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', [False, True], ids=['intact', 'missing_zero_difference'])
async def test_second_reopen_does_not_forget_zero_sick_pay(sick_reopen_case, missing):
    from app.services.sick_leave_pay import SickLeavePayConfigError

    case = sick_reopen_case
    s = case.sample
    first_url = case.trial_url((await case.register_reopen())['id'])
    first_body = submission(case, await quote(case, first_url))
    first_body['sick_leave_review']['days'][0]['already_paid'] = '25'
    first_saved = await save(case, first_url, first_body)
    assert Decimal(first_saved['proposed']['gross_pay']) == 100000
    response = await case.specialist.post(first_url + '/lock', json=lock_request(first_saved, 'lock-zero'))
    assert response.status_code == 200, response.text
    second_id = response.json()['replacement_detail_id']
    async with s.factory.begin() as db:
        second = await db.get(PayrollDetail, second_id)
        second_review = second.sick_leave_pay_basis['review_id']
        assert second_review != case.initial_review['id']
        assert not (await load_unsettled_attendance(db, employee_id=s.eid, start=FIRST, end=LAST)).days
        if missing:
            second.sick_leave_pay_basis = None
    next_url = case.trial_url((await case.register_reopen('repeat-zero'))['id'])
    before = await case.stored_state()
    request = {'employee_id': s.eid}
    current = await case.specialist.post(next_url + '/sick-leave', json=request)
    if missing:
        async with s.factory() as db:
            with pytest.raises(SickLeavePayConfigError, match='已锁定工资的病假记录无法核对'):
                await load_unsettled_attendance(db, employee_id=s.eid, start=FIRST, end=LAST)
        assert current.status_code == 409, current.text
        assert (await case.specialist.post(next_url, json=request)).status_code == 409
        independent, logged = await s.login(is_admin=True)
        assert logged.status_code == 200
        assert await read_receipt(independent, first_url + '/lock', s.eid) == response.json()
        assert await read_receipt(independent, next_url + '/lock', s.eid) is None
        assert (await independent.get(next_url + '/saved', params=request)).json() is None
        assert await case.stored_state() == before
        return
    assert current.status_code == 200, current.text
    assert current.json()['original_detail_id'] == second_id
    last = await save(case, next_url, submission(case, current.json()['sick_leave']))
    assert Decimal(last['proposed']['gross_pay']) == 100015
    locked = await case.specialist.post(next_url + '/lock', json=lock_request(last, 'lock-repeat'))
    assert locked.status_code == 200, locked.text
    third_id = locked.json()['replacement_detail_id']
    independent, logged = await s.login(is_admin=True)
    assert logged.status_code == 200
    assert await read_receipt(independent, next_url + '/lock', s.eid) == locked.json()
    for detail_id, delta in ((case.original.id, 15), (second_id, 0), (third_id, 15)):
        item = await independent.get(f'/api/v1/payroll/details/{detail_id}')
        assert item.status_code == 200, item.text
        assert Decimal(item.json()['sick_leave']['result']['adjustment']) == delta
    after = await case.stored_state()
    assert after['current'] == [(third_id,)]
    assert after['ledger'][0].cumulative_income == 100015
    assert after['original_reviews'] == before['original_reviews']


@pytest.mark.asyncio
@pytest.mark.parametrize('decisions,final_net,net_change,reversal_only', [
    pytest.param(('carry', 'carry'), '92496.00', '-11.25', False, id='carry-both'),
    pytest.param(('included', 'included'), '92482.25', '-25.00', False, id='include-both'),
    pytest.param(('included', 'carry'), '92481.00', '-26.25', False, id='include-supplement'),
    pytest.param(('carry', 'included'), '92497.25', '-10.00', False, id='include-reversal'),
    pytest.param(('carry',), '92497.25', '-11.25', False, id='single-supplement-carried'),
    pytest.param(('included',), '92482.25', '-26.25', False, id='single-supplement-included'),
    pytest.param(('carry',), '92481.00', '-11.25', True, id='single-reversal-carried'),
    pytest.param(('included',), '92482.25', '-10.00', True, id='single-reversal-included'),
])
async def test_corrected_sick_leave_combines_with_original_adjustment_choices(
    sick_reopen_case, decisions, final_net, net_change, reversal_only,
):
    from types import SimpleNamespace

    from sqlalchemy import delete

    from app.models.payroll import PayrollAdjustment
    from app.models.payroll_reopen_trial import PayrollReopenTrial
    from app.services.payroll_tax_settlement import digest
    from tests.sick_reopen_fixture import REOPEN_GRANTS
    from tests.test_payroll_reopen_adjustments import (
        ROOT, adjust, choices, ok, rows_with_amounts, snapshot as adjustment_snapshot,
    )

    case = sick_reopen_case
    sample, original = case.sample, case.original
    grants = [*REOPEN_GRANTS, 'payroll:adjust']
    expected_final, expected_change = Decimal(final_net), Decimal(net_change)
    expected_base_net, expected_tax = Decimal('92482.25'), Decimal('6920.25')
    original_url = f'{ROOT}/details/{original.id}'
    detail_ids = select(PayrollDetail.id).where(
        PayrollDetail.task_id == original.task_id, PayrollDetail.employee_id == sample.eid,
    )
    case.specialist = await role_login(sample, grants, VISIBLE)
    specialist = case.specialist
    identity = ok(await specialist.get('/api/v1/auth/me'))
    assert not identity['is_super'] and identity['user_id'] == sample.uid
    assert set(identity['permissions']) == set(grants)
    try:
        additions = []
        original_final = Decimal('92493.50')
        if not reversal_only:
            additions.append(await adjust(specialist, original.id, 'supplement', '15.00', '合成原工资补发十五元'))
            original_final += Decimal('15.00')
        if reversal_only or len(decisions) == 2:
            last = additions[-1]['id'] if additions else 0
            additions.append(await adjust(specialist, original.id, 'reversal', '-1.25', '合成原工资扣回一元二角五分', last))
            original_final -= Decimal('1.25')
        original_view = ok(await specialist.get(original_url))
        assert original_view['sick_leave'] == case.original_statement['sick_leave']
        assert Decimal(original_view['tax']) == original.tax == Decimal('6921.50')
        assert Decimal(original_view['net_pay']) == original.net_pay == Decimal('92493.50')
        assert Decimal(original_view['final_net_pay']) == original_final

        revision = await case.register_reopen('reopen-sick-and-adjustments')
        url = case.trial_url(revision['id'])
        selection = SimpleNamespace(sample=sample, original=original, revision=revision, additions=additions)
        old_quote = await quote(case, url)
        assert [row['sick_minutes'] for row in old_quote['days']] == [240]
        old_preview = ok(await specialist.post(url, json=submission(case, old_quote)))
        old_review = old_preview['adjustment_review']
        assert old_review['complete'] is False and old_review['proposed_final_net'] is None

        corrected = await case.correct_sick_leave()
        assert corrected.sick_minutes == 120 and corrected.approval_id != case.original_source.approval_id
        current_quote = await quote(case, url)
        assert current_quote['quote_ref'] != old_quote['quote_ref']
        assert [row['sick_minutes'] for row in current_quote['days']] == [120]
        sick_body = submission(case, current_quote)
        before = await case.stored_state()
        adjustments_before = await adjustment_snapshot(selection)

        # 使用已更正的病假和更正前的调整核对编号，仍应拒绝。
        stale = {**sick_body, **choices(selection, old_review['reference'], decisions)}
        denied = await specialist.post(url, json=stale)
        assert denied.status_code == 409 and denied.json()['code'] == 'PAYROLL_REOPEN_ADJUSTMENTS_CHANGED'
        reader, login = await sample.login()
        assert login.status_code == 200 and reader.cookies['session_id'] != specialist.cookies['session_id']
        assert ok(await reader.get(original_url)) == original_view
        assert ok(await reader.get(url + '/saved', params={'employee_id': sample.eid})) is None
        assert await read_receipt(reader, url + '/lock', sample.eid) is None
        assert await case.stored_state() == before
        assert await adjustment_snapshot(selection) == adjustments_before

        preview = ok(await specialist.post(url, json=sick_body))
        review = preview['adjustment_review']
        assert review['reference'] != old_review['reference']
        assert [row['id'] for row in review['rows']] == [row['id'] for row in additions]
        body = {**sick_body, **choices(selection, review['reference'], decisions)}
        saved = await save(case, url, body)
        checked = saved['adjustment_review']
        assert checked['complete'] is True and [row['decision'] for row in checked['rows']] == list(decisions)
        assert Decimal(checked['original_final_net']) == original_final
        assert Decimal(checked['proposed_final_net']) == expected_final
        assert Decimal(saved['proposed']['gross_pay']) == Decimal('100002.50')
        assert Decimal(saved['proposed']['net_pay']) == expected_base_net
        assert Decimal(saved['proposed']['tax']) == expected_tax
        assert Decimal(saved['net_difference']) == expected_change
        assert await case.stored_state() == before
        async with sample.factory() as db:
            draft = await db.get(PayrollReopenTrial, saved['saved_trial']['id'])
            assert draft.actor_user_id == sample.uid and draft.snapshot['adjustment_review'] == checked
            assert draft.snapshot['calculation']['sick_leave']['submitted']['quote_ref'] == current_quote['quote_ref']

        lock_url = url + '/lock'
        payload = lock_request(saved, 'lock-sick-and-adjustments')
        receipt = ok(await specialist.post(lock_url, json=payload))
        current_id = receipt['replacement_detail_id']
        assert current_id != original.id and receipt['original_detail_id'] == original.id
        assert receipt['status'] == 'locked' and receipt['payment_status'] == 'unconfirmed'
        assert receipt['saved_trial_id'] == saved['saved_trial']['id']
        assert Decimal(receipt['net_difference']) == expected_change

        fresh, login = await sample.login()
        assert login.status_code == 200 and fresh.cookies['session_id'] != specialist.cookies['session_id']
        assert await read_receipt(fresh, lock_url, sample.eid) == receipt
        assert ok(await fresh.get(original_url)) == original_view
        replacement = ok(await fresh.get(f'{ROOT}/details/{current_id}'))
        assert (Decimal(replacement['net_pay']), Decimal(replacement['final_net_pay']), Decimal(replacement['tax'])) == (
            expected_base_net, expected_final, expected_tax,
        )
        retained = [(row['adjust_type'], row['amount'], row['reason'])
                    for row, decision in zip(additions, decisions, strict=True) if decision == 'carry']
        assert rows_with_amounts(replacement['adjustments'], 'type') == retained
        assert {row['id'] for row in replacement['adjustments']}.isdisjoint({row['id'] for row in additions})
        adopted = replacement['sick_leave']
        assert adopted['quote_ref'] == current_quote['quote_ref']
        assert [row['sick_minutes'] for row in adopted['days']] == [120]
        assert Decimal(adopted['result']['adjustment']) == Decimal('2.50')
        [current] = ok(await fresh.get(f'{ROOT}/tasks/{original.task_id}/details'))['items']
        assert current['id'] == current_id and Decimal(current['final_net_pay']) == expected_final

        after = await case.stored_state()
        for key in ('original_detail', 'original_task', 'original_reviews', 'original_items',
                    'approvals', 'effects', 'leaves'):
            assert after[key] == before[key], key
        assert after['current'] == [(current_id,)]
        [old_ledger], [ledger] = before['ledger'], after['ledger']
        assert ledger.id == old_ledger.id and ledger.version == old_ledger.version + 1
        assert ledger.months_paid == old_ledger.months_paid
        assert ledger.cumulative_income == Decimal('100002.50')
        assert ledger.cumulative_tax_paid == expected_tax
        assert ledger.cumulative_special_deduction == old_ledger.cumulative_special_deduction
        assert after['tax_history'][:-1] == before['tax_history']
        generation = after['tax_history'][-1]
        assert (generation.ledger_version, generation.cause_revision_id) == (ledger.version, revision['id'])
        [entry] = generation.snapshot['entries']
        assert (entry['anchor_detail_id'], entry['effective_detail_id']) == (original.id, current_id)

        posted = await adjustment_snapshot(selection)
        assert [row for row in posted[2] if row.detail_id == original.id] == adjustments_before[2]
        copies = [row for row in posted[2] if row.detail_id == current_id]
        assert [(row.adjust_type, row.amount, row.reason) for row in copies] == retained
        assert all(row.tax_effect == 0 for row in copies)
        async with sample.factory() as db:
            current_detail = await db.get(PayrollDetail, current_id)
            assert current_detail.original_detail_id == original.id and current_detail.revision_no == original.revision_no + 1
            assert entry['source_ref'] == digest(current_detail.tax_snapshot)
            [new_review] = (await db.scalars(select(SickLeavePayrollReview).where(
                SickLeavePayrollReview.detail_id == current_id,
            ))).all()
            assert new_review.id == adopted['review']['id'] != case.initial_review['id']
            assert new_review.quote_ref == current_quote['quote_ref'] and new_review.actor_id == sample.uid
            assert not (await load_unsettled_attendance(db, employee_id=sample.eid, start=FIRST, end=LAST)).days
        assert ok(await specialist.post(lock_url, json=payload)) == receipt
        assert await case.stored_state() == after
        assert await adjustment_snapshot(selection) == posted
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(
                detail_ids.where(PayrollDetail.id != original.id),
            )))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id == original.id))
