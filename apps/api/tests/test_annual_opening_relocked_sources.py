"""服务器隔离库检查重新锁定后的年度期初原件与有效收入来源。"""

from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.annual_opening_review import AnnualOpeningReview
from app.models.annual_payment import AnnualPaymentPlan
from app.models.payroll import PayrollCurrentDetail, PayrollDetail
from app.models.payroll_reopen import PayrollReopenRevision
from app.models.payroll_reopen_trial import PayrollReopenTrial
from tests.test_annual_opening_native_api import append_plan
from tests.test_annual_opening_native_sources import native_wages, read, sources  # noqa: F401
from tests.test_annual_opening_reviews_api import form
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS, VISIBLE, change_salary, lock_request, register,
    relock_storage, remove_synthetic_history, save_trial,
)
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_reopen_tax_projection import protected_rows
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401


YEAR = {'year': 2026}
ROOT = '/api/v1/payroll'


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest_asyncio.fixture
async def relocked_opening(native_wages):
    sample = native_wages
    task_id = sample.tids[0]
    try:
        original = await _lock(sample, task_id)
        [first_wage] = (await read(sample))['wages']
        writer = await role_login(sample, [*TRIAL_GRANTS, 'payroll:lock', 'salary:write'], VISIBLE)
        revision = await register(writer, f'{ROOT}/tasks/{task_id}/reopen', sample.eid, 'opening-relock')
        trial_url = f"{ROOT}/tasks/{task_id}/reopen/revisions/{revision['id']}/trial"
        await change_salary(sample, '110000')
        saved = await save_trial(writer, trial_url, sample.eid, 'opening-save')
        receipt = ok(await writer.post(trial_url + '/lock', json=lock_request(saved, 'opening-lock')))

        # 同月另一真实工资继续独立读取；重新试算使它采用重锁之后的当前税资料。
        ok(await sample.retrial(1))
        other = await _lock(sample, sample.tids[1])
        profile_path = f'/api/v1/hr/employees/{sample.eid}/salary-profile'
        profile = ok(await sample.a.get(profile_path + 's'))
        ok(await sample.a.put(profile_path, json={
            'expected_configuration_token': profile['configuration_token'], 'effective_from': '2026-12-01',
            'annual_salary': '120000', 'annual_payout_mode': 'quarterly', 'monthly_payout_ratio': '1',
        }))
        await append_plan(sample)
        sample.native_api_path = f'/api/v1/hr/employees/{sample.eid}/annual-opening-sources/native'
        sample.review_path = f'/api/v1/hr/employees/{sample.eid}/annual-opening-sources/reviews'
        yield SimpleNamespace(sample=sample, original=original, writer=writer,
            prior_snapshot=first_wage['snapshot'], replacement_id=receipt['replacement_detail_id'],
            other=other, trial=saved['saved_trial']['id'])
    finally:
        async with sample.factory.begin() as db:
            revisions = select(PayrollReopenRevision.id).join(
                PayrollDetail, PayrollDetail.id == PayrollReopenRevision.original_detail_id,
            ).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid)
            await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.employee_id == sample.eid))
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == sample.eid))
            await remove_synthetic_history(db, sample.eid)
            await db.execute(delete(PayrollReopenTrial).where(PayrollReopenTrial.revision_id.in_(revisions)))
            await db.execute(delete(PayrollReopenRevision).where(PayrollReopenRevision.id.in_(revisions)))


async def relogin(case):
    reader, logged = await case.sample.login()
    assert logged.status_code == 200, logged.text
    assert reader.cookies['session_id'] != case.writer.cookies['session_id']
    me = ok(await reader.get('/api/v1/auth/me'))
    assert me['user_id'] == case.sample.uid and me['is_super'] is False
    return reader


@pytest.mark.asyncio
async def test_opening_uses_current_relocked_amount_and_keeps_distinct_same_month_wages(relocked_opening):
    case = relocked_opening
    s = case.sample
    reader = await relogin(case)
    public = ok(await reader.get(s.native_api_path, params=YEAR))
    assert public['status'] == 'REVIEW_REQUIRED'
    [month] = public['months']
    assert month['period'] == '2026-11'
    original_id = case.original.id
    wages = {row['detail_id']: row for row in month['wages']}
    assert set(wages) == {original_id, case.replacement_id, case.other.id}
    assert not wages[original_id]['can_select_for_opening']
    assert str(case.replacement_id) in wages[original_id]['message']
    assert wages[case.replacement_id]['can_select_for_opening'] and wages[case.other.id]['can_select_for_opening']
    assert not any(row['issues'] for row in wages.values())
    assert [Decimal(wages[detail_id]['gross_pay']) for detail_id in (original_id, case.replacement_id, case.other.id)] == [
        Decimal('100000'), Decimal('110000'), Decimal('120000'),
    ]
    assert [Decimal(row['amount']) for row in wages[case.replacement_id]['items'] if row['item_type'] == 'income'] == [
        Decimal('110000'),
    ]
    original = ok(await reader.get(f'{ROOT}/details/{original_id}'))
    latest = ok(await reader.get(f'{ROOT}/details/{case.replacement_id}'))
    assert Decimal(wages[original_id]['original_tax']['income_tax']) == Decimal(original['tax'])
    assert Decimal(wages[case.replacement_id]['original_tax']['income_tax']) == Decimal(latest['tax'])
    raw = {row['detail_id']: row for row in (await read(s))['wages']}
    assert raw[original_id]['snapshot'] == case.prior_snapshot
    assert raw[case.replacement_id]['snapshot']['detail']['original_detail_id'] == original_id

    before = await protected_rows(s), await relock_storage(s, case.original.task_id)
    request = await form(s, reader)
    assert {row['detail_id'] for row in request['confirmations']} == {case.replacement_id, case.other.id}
    stale = deepcopy(request)
    stale['confirmations'][0].update(detail_id=original_id,
        expected_snapshot_digest=wages[original_id]['native_snapshot_digest'])
    denied = await reader.post(s.review_path, params=YEAR, json=stale)
    assert denied.status_code == 409, denied.text
    unchanged = ok(await (await relogin(case)).get(s.review_path, params=YEAR))
    assert unchanged['total'] == 0
    assert (await protected_rows(s), await relock_storage(s, case.original.task_id)) == before
    saved_review = ok(await reader.post(s.review_path, params=YEAR, json=request), 201)['review']
    assert saved_review['months'] == [{'period': '2026-11', 'amount': '0.00', 'wage_count': 2}]
    assert (await protected_rows(s), await relock_storage(s, case.original.task_id)) == before
    async with s.factory() as db:
        row = await db.get(AnnualOpeningReview, saved_review['id'])
        assert {original['detail_id'] for original in row.sources['native_snapshots']} == set(wages)
        assert {channel['detail_id'] for wage in row.sources['normalized']['wages'] for channel in wage['channels']} == {
            case.replacement_id, case.other.id,
        }
    history = ok(await (await relogin(case)).get(s.review_path, params=YEAR))
    assert history['total'] == 1 and history['items'][0]['status'] == 'CURRENT'


@pytest.mark.asyncio
@pytest.mark.parametrize('damage', ['current_pointer', 'parent_link', 'saved_trial'])
async def test_opening_rejects_broken_relock_chain_and_keeps_actual_records(relocked_opening, damage):
    case = relocked_opening
    s = case.sample
    request = await form(s, case.writer)
    # 仅让当前测试生成的行模拟损坏，保持合法外键及其余资料，走真实读取和保存入口。
    async with s.factory.begin() as db:
        if damage == 'current_pointer':
            current = await db.get(PayrollCurrentDetail, (case.original.task_id, s.eid))
            assert current.detail_id == case.replacement_id
            current.detail_id = case.original.id
        elif damage == 'parent_link':
            replacement = await db.get(PayrollDetail, case.replacement_id)
            assert replacement.employee_id == s.eid and replacement.original_detail_id == case.original.id
            replacement.original_detail_id = case.other.id
        else:
            trial = await db.get(PayrollReopenTrial, case.trial)
            snapshot = deepcopy(trial.snapshot)
            snapshot['summary']['proposed']['gross_pay'] = '1.00'
            trial.snapshot = snapshot

    before = await sources(s), await relock_storage(s, case.original.task_id), await read(s)
    reader = await relogin(case)
    inventory = ok(await reader.get(s.native_api_path, params=YEAR))
    assert inventory['status'] == 'NEEDS_REVIEW'
    [month] = inventory['months']
    wages = {row['detail_id']: row for row in month['wages']}
    for detail_id in (case.original.id, case.replacement_id):
        assert not wages[detail_id]['can_select_for_opening']
        assert 'ORIGINAL_WAGE_LINK_REQUIRES_REVIEW' in {issue['code'] for issue in wages[detail_id]['issues']}
    assert wages[case.other.id]['can_select_for_opening']
    denied = await reader.post(s.review_path, params=YEAR, json=request)
    assert denied.status_code == 409, denied.text
    history = ok(await (await relogin(case)).get(s.review_path, params=YEAR))
    assert history['status'] == 'NEEDS_REVIEW' and history['total'] == 0
    assert (await sources(s), await relock_storage(s, case.original.task_id), await read(s)) == before
