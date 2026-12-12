"""不同月份的外部原表由各自上传人确认，齐签后才用于工资。"""
import pytest
import pytest_asyncio

from app.models.annual_payment import AnnualPaymentPlan
from app.services.annual_opening_adoption import payroll_review
from app.services.annual_opening_source_review import _opening
from app.services.annual_payment_projection import AnnualPaymentError
from tests.test_annual_opening_native_api import native_api  # noqa: F401
from tests.test_annual_opening_native_sources import native_wages, sources  # noqa: F401
from tests.test_annual_opening_reviews_api import form, review_api  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_legacy_payroll_sources import mapping, payload, source_rows, wage
from tests.test_opening_payroll_adoption import (
    YEAR, adopt_form, adoption_api, assert_original, external_wage, link_original,
    login_peer_specialist, opening_plan, read_review, saved_rows, upload_original,
)
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401

SEPTEMBER = '2026-09'
OCTOBER = '2026-10'
NOVEMBER = '2026-11'
TOTAL = '200.00'
EXPECTED_PREVIEW = [
    dict(period=SEPTEMBER, amount='150.00', wage_count=1, source='external'),
    dict(period=OCTOBER, amount='50.00', wage_count=1, source='external'),
    dict(period=NOVEMBER, amount='0.00', wage_count=1, source='system_preferred'),
]
EXPECTED_MONTHS = [dict(period=row['period'], amount=row['amount']) for row in EXPECTED_PREVIEW]


@pytest_asyncio.fixture
async def two_uploaders(adoption_api):
    s = adoption_api
    legacy = await send_confirmation(s, s.specialist, await form(s, s.specialist))
    assert legacy['payroll_integration'] is False
    s.legacy_reviews = await saved_rows(s, s.eid)
    assert len(s.legacy_reviews) == 1 and s.legacy_reviews[0]['id'] == legacy['id']
    s.peer, s.peer_id = await login_peer_specialist(s)
    s.multi_plan = await opening_plan(s, s.eid, TOTAL)
    s.multi_mapping, _ = await mapping(s)
    s.september = await external_wage(s, s.multi_mapping, s.eid, period=SEPTEMBER, amount='150.00', kind='csv')
    s.september_doc = await upload_original(s, s.september, 'csv')
    await link_original(s, s.eid, s.september, s.september_doc)
    s.october = await external_wage(s, s.multi_mapping, s.eid, period=OCTOBER, amount='50.00', kind='xlsx')
    s.october_doc = await upload_original(s, s.october, 'xlsx', client=s.peer, uploader_id=s.peer_id)
    await link_original(s, s.eid, s.october, s.october_doc, client=s.peer, linker_id=s.peer_id)
    s.november = await external_wage(s, s.multi_mapping, s.eid, period=NOVEMBER, amount='75.00', kind='csv')
    return s


async def trial_opening_source(s):
    async with s.factory() as db:
        plan = await db.get(AnnualPaymentPlan, s.multi_plan)
        return await payroll_review(db, plan, _opening(plan.opening_balance, plan.year))


async def send_confirmation(s, actor, body, *, status=201):
    response = await actor.post(s.review_path, params=YEAR, json=body)
    assert response.status_code == status, response.text
    return response.json()


async def confirm_both(s):
    first = await send_confirmation(s, s.specialist, await adopt_form(s, s.specialist))
    assert first['review']['status'] == 'AWAITING_UPLOADERS' and first['payroll_integration'] is False
    second = await send_confirmation(s, s.peer, await adopt_form(s, s.peer))
    assert second['payroll_integration'] is True
    return second['review']


@pytest.mark.asyncio
async def test_external_uploaders_confirm_their_own_months_before_payroll_can_use_them(two_uploaders):
    s = two_uploaders
    outside, _ = await login_peer_specialist(s)
    before = await read_review(s.b, s.review_path)
    assert before['total'] == 1 and before['payroll_integration'] is False
    locked_payroll, external_sources = await sources(s), await source_rows(s)
    for worker, period in ((s.specialist, SEPTEMBER), (s.peer, OCTOBER)):
        ready = await read_review(worker, s.review_path)
        assert ready['status'] == 'REVIEW_REQUIRED' and ready['external_documents_pending'] is False
        assert ready['my_periods'] == [period] and ready['pending_uploaders'] == 2
        assert ready['can_save'] is True and ready['adoption_available'] is True
        assert ready['external_months'] == EXPECTED_PREVIEW and ready['configuration_token']

    first_body = await adopt_form(s, s.specialist)
    unrefreshed_peer_body = await adopt_form(s, s.peer)
    for worker in (outside, s.a):
        unavailable = await read_review(worker, s.review_path)
        assert unavailable['can_save'] is False and unavailable['adoption_available'] is False
        assert unavailable['configuration_token'] is None and unavailable['external_months'] == []
        await send_confirmation(s, worker, first_body, status=403)
        assert await read_review(s.b, s.review_path) == before
        assert await saved_rows(s, s.eid) == s.legacy_reviews
        assert await sources(s) == locked_payroll and await source_rows(s) == external_sources

    first = await send_confirmation(s, s.specialist, first_body)
    assert first['idempotent'] is False and first['payroll_integration'] is False
    receipt = first['review']
    assert receipt['status'] == 'AWAITING_UPLOADERS' and receipt['created_by'] == s.uid
    with pytest.raises(AnnualPaymentError):
        await trial_opening_source(s)

    waiting = await read_review(s.specialist, s.review_path)
    assert waiting['status'] == 'REVIEW_REQUIRED'
    assert waiting['my_periods'] == [SEPTEMBER] and waiting['pending_uploaders'] == 1
    assert waiting['can_save'] is False and waiting['adoption_available'] is False
    assert waiting['external_months'] == [] and waiting['configuration_token'] is None
    remaining = await read_review(s.peer, s.review_path)
    assert remaining['status'] == 'REVIEW_REQUIRED'
    assert remaining['my_periods'] == [OCTOBER] and remaining['pending_uploaders'] == 1
    assert remaining['can_save'] is True and remaining['adoption_available'] is True
    assert remaining['external_months'] == EXPECTED_PREVIEW and remaining['configuration_token']

    independent = await read_review(s.b, s.review_path)
    assert independent['payroll_integration'] is False
    assert any(row['id'] == receipt['id'] and row['status'] == 'AWAITING_UPLOADERS' for row in independent['items'])
    partial_rows = await saved_rows(s, s.eid)
    retry = await send_confirmation(s, s.specialist, first_body)
    assert retry['idempotent'] is True and retry['id'] == first['id'] and retry['payroll_integration'] is False
    assert retry['review']['status'] == 'AWAITING_UPLOADERS'
    assert await read_review(s.b, s.review_path) == independent and await saved_rows(s, s.eid) == partial_rows

    second_body = await adopt_form(s, s.peer)
    assert second_body['expected_configuration_token'] != unrefreshed_peer_body['expected_configuration_token']
    await send_confirmation(s, s.specialist, second_body, status=403)
    await send_confirmation(s, s.a, second_body, status=403)
    await send_confirmation(s, s.peer, unrefreshed_peer_body, status=409)
    assert await read_review(s.b, s.review_path) == independent and await saved_rows(s, s.eid) == partial_rows
    assert await sources(s) == locked_payroll and await source_rows(s) == external_sources
    with pytest.raises(AnnualPaymentError):
        await trial_opening_source(s)

    second = await send_confirmation(s, s.peer, second_body)
    assert second['idempotent'] is False and second['payroll_integration'] is True
    adopted = second['review']
    assert adopted['id'] != receipt['id'] and adopted['created_by'] == s.peer_id
    assert adopted['opening']['paid_annual'] == TOTAL
    assert adopted['months'] == [dict(row, wage_count=1) for row in EXPECTED_MONTHS]
    final = await read_review(s.b, s.review_path)
    assert final['payroll_integration'] is True
    current, = [row for row in final['items'] if row['payroll_integration'] and row['status'] == 'CURRENT']
    assert current['id'] == adopted['id'] and current['digest'] == adopted['digest']
    completed_rows = {row['id']: row for row in await saved_rows(s, s.eid)}
    assert all(completed_rows[row['id']] == row for row in partial_rows)
    assert completed_rows[s.legacy_reviews[0]['id']] == s.legacy_reviews[0]
    assert (await read_review(s.peer, s.review_path))['pending_uploaders'] == 0
    used = await trial_opening_source(s)
    assert used == dict(review_id=adopted['id'], digest=adopted['digest'], paid_annual=TOTAL, months=EXPECTED_MONTHS)
    assert await sources(s) == locked_payroll and await source_rows(s) == external_sources
    await assert_original(s, s.eid, s.september_doc, s.september)
    await assert_original(s, s.eid, s.october_doc, s.october, uploader_id=s.peer_id, linker_id=s.peer_id)


@pytest.mark.asyncio
async def test_adoption_survives_skipped_month_version_change_but_new_missing_month_invalidates_it(two_uploaders):
    s = two_uploaders
    protected = await sources(s)
    adopted = await confirm_both(s)
    initial = await trial_opening_source(s)
    saved = await saved_rows(s, s.eid)
    assert initial['review_id'] == adopted['id'] and initial['months'] == EXPECTED_MONTHS

    skipped_version, _, _ = s.november
    revised, replay = await wage(s, s.multi_mapping, data=payload('900.00', period=NOVEMBER),
        wage_key=f'PAY-{NOVEMBER}', content=b'updated synthetic payroll for the ignored November source',
        expected=skipped_version.digest)
    assert not replay and revised.version == 2 and revised.previous_digest == skipped_version.digest
    assert await trial_opening_source(s) == initial
    unchanged = await read_review(s.b, s.review_path)
    assert unchanged['payroll_integration'] is True
    assert any(row['id'] == adopted['id'] and row['status'] == 'CURRENT' for row in unchanged['items'])
    assert await saved_rows(s, s.eid) == saved and await sources(s) == protected

    new_month = await external_wage(s, s.multi_mapping, s.eid, period='2026-08', amount='20.00', kind='csv')
    document = await upload_original(s, new_month, 'csv')
    await link_original(s, s.eid, new_month, document)
    with pytest.raises(AnnualPaymentError, match='重新逐月确认'):
        await trial_opening_source(s)
    invalidated = await read_review(s.b, s.review_path)
    assert invalidated['external_documents_pending'] is False and invalidated['payroll_integration'] is False
    retained, = [row for row in invalidated['items'] if row['id'] == adopted['id']]
    assert retained['digest'] == adopted['digest'] and retained['status'] == 'NEEDS_REVIEW'
    stale = await read_review(s.specialist, s.review_path)
    assert stale['my_periods'] == ['2026-08', SEPTEMBER] and stale['pending_uploaders'] == 2
    assert await saved_rows(s, s.eid) == saved and await sources(s) == protected
    await assert_original(s, s.eid, document, new_month)
