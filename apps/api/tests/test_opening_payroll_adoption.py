"""薪资专员实际确认逐月期初来源，原工资、税费与历史核对保留。"""
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.core.session import invalidate_sessions_for_users
from app.models.annual_opening_review import AnnualOpeningReview
from app.models.legacy_payroll_document import LegacyPayrollDocumentCell, LegacyPayrollDocumentLink
from app.models.payroll_source_document import PayrollSourceBlob, PayrollSourceDocument
from app.models.system import Employee, User, UserRole
from app.services.payroll_source_documents import original_bytes
from tests.rbac_client import patch_user
from tests.test_annual_opening_native_api import native_api  # noqa: F401
from tests.test_annual_opening_native_sources import native_wages, sources  # noqa: F401
from tests.test_annual_opening_reviews_api import SENSITIVE, form, keys, review_api, writer  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_legacy_payroll_document_links import file_and_positions
from tests.test_legacy_payroll_document_links_api import WRITE, create_body
from tests.test_legacy_payroll_sources import mapping, payload, source_rows, wage
from tests.test_payroll_source_documents_api import role_client
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401

YEAR = {'year': 2026}


@pytest_asyncio.fixture
async def adoption_api(review_api):
    s = review_api
    s.admin = s.a
    s.adoption_documents = []
    s.adoption_peer_ids = []
    assert (await patch_user(s.a, s.uid, {'employee_id': s.native_api_other})).status_code == 200
    try:
        s.specialist = await role_client(s, permissions=WRITE)
        me = await s.specialist.get('/api/v1/auth/me')
        assert me.status_code == 200 and s.specialist.cookies.get('session_id')
        assert me.json()['user_id'] == s.uid and not me.json()['is_super']
        assert me.json()['employee_id'] == s.native_api_other
        yield s
    finally:
        async with s.factory() as db:
            selected = LegacyPayrollDocumentLink.document_id.in_(s.adoption_documents)
            link_ids = list((await db.scalars(select(LegacyPayrollDocumentLink.id).where(selected)
                .order_by(LegacyPayrollDocumentLink.id.desc()))).all())
            await db.execute(delete(LegacyPayrollDocumentCell).where(LegacyPayrollDocumentCell.first_link_id.in_(link_ids)))
            for link_id in link_ids:
                await db.execute(delete(LegacyPayrollDocumentLink).where(LegacyPayrollDocumentLink.id == link_id))
            hashes = select(PayrollSourceDocument.blob_digest).where(PayrollSourceDocument.id.in_(s.adoption_documents))
            digests = list((await db.scalars(hashes)).all())
            await db.execute(delete(PayrollSourceDocument).where(PayrollSourceDocument.id.in_(s.adoption_documents)))
            await db.execute(delete(PayrollSourceBlob).where(PayrollSourceBlob.digest.in_(digests),
                ~PayrollSourceBlob.digest.in_(select(PayrollSourceDocument.blob_digest))))
            if s.adoption_peer_ids:
                await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.created_by.in_(s.adoption_peer_ids)))
                await db.execute(delete(UserRole).where(UserRole.user_id.in_(s.adoption_peer_ids)))
                await db.execute(delete(User).where(User.id.in_(s.adoption_peer_ids)))
            await db.commit()
        if s.adoption_peer_ids:
            await invalidate_sessions_for_users(s.redis, s.adoption_peer_ids)


async def login_peer_specialist(s):
    username, password = f'adoption-{uuid4().hex[:16]}', uuid4().hex
    async with s.factory() as db:
        peer = User(username=username, password_hash=hash_password(password), status='active', must_change_password=False)
        db.add(peer)
        await db.flush()
        db.add(UserRole(user_id=peer.id, role_id=s.rid))
        await db.commit()
        s.adoption_peer_ids.append(peer.id)
    client = s.client()
    login = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert login.status_code == 200 and client.cookies.get('session_id')
    client.headers['X-CSRF-Token'] = client.cookies['csrf_token']
    response = await client.get('/api/v1/auth/me')
    assert response.status_code == 200
    identity = response.json()
    assert identity['user_id'] == peer.id != s.uid and not identity['is_super']
    assert set(identity['permissions']) == set(WRITE)
    assert identity['field_visibility']['payroll:view_amount']['payroll'] == 'visible'
    return client, peer.id


async def read_review(client, path):
    response = await client.get(path, params=YEAR)
    assert response.status_code == 200, response.text
    value = response.json()
    assert not keys(value) & SENSITIVE
    return value


async def adopt_form(s, client):
    return dict(await form(s, client), adopt_for_payroll=True)


async def saved_rows(s, employee_id):
    async with s.factory() as db:
        rows = await db.scalars(select(AnnualOpeningReview).where(
            AnnualOpeningReview.employee_id == employee_id).order_by(AnnualOpeningReview.id))
        return [{column.name: deepcopy(getattr(row, column.name))
            for column in AnnualOpeningReview.__table__.columns} for row in rows]


async def opening_plan(s, employee_id, paid):
    path = f'/api/v1/hr/employees/{employee_id}/annual-payment-plans'
    previous = await s.a.get(path, params=YEAR)
    assert previous.status_code == 200, previous.text
    response = await s.a.post(path, params=YEAR, json=dict(
        expected_configuration_token=previous.json()['configuration_token'],
        month_ratios=[dict(month=12, ratio='1')], reason='隔离核对逐月年度款合计',
        opening_balance=dict(through_period='2026-11', paid_annual=paid, pending_deductions=[])))
    assert response.status_code == 201, response.text
    return response.json()['id']


async def external_wage(s, employee_mapping, employee_id, *, period, amount, kind):
    async with s.factory() as db:
        number = (await db.get(Employee, employee_id)).employee_no
    data = payload(amount, period=period)
    data['income_items'][0]['label'] = '基本工资'
    data['income_items'][1]['label'] = '年度款'
    content, positions = file_and_positions(data, kind=kind, number=number, number_kind='system')
    positions['items'].sort(key=lambda item: item['item_key'])
    wage_version, _ = await wage(s, employee_mapping, data=data, content=content, wage_key=f'PAY-{period}')
    return wage_version, positions, content


async def upload_original(s, original, kind, *, client=None, uploader_id=None):
    _, _, content = original
    mime = 'text/csv' if kind == 'csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    registration = await (client or s.specialist).post('/api/v1/payroll/source-documents',
        data={'request_key': str(uuid4())}, files={'file': (f'合成原工资.{kind}', content, mime)})
    assert registration.status_code == 201, registration.text
    document_id = UUID(registration.json()['document_id'])
    s.adoption_documents.append(document_id)
    async with s.factory() as db:
        document = await db.get(PayrollSourceDocument, document_id)
        assert document.created_by == (s.uid if uploader_id is None else uploader_id)
    return document_id


async def link_original(s, employee_id, original, document_id, *, client=None, linker_id=None):
    wage_version, positions, _ = original
    path = f'/api/v1/hr/employees/{employee_id}/legacy-payroll-document-links'
    response = await (client or s.specialist).post(path, params=YEAR, json=create_body(wage_version, document_id, positions))
    assert response.status_code == 201, response.text
    link = response.json()['link']
    assert link['created_by'] == (s.uid if linker_id is None else linker_id)
    assert link['integrity_verified'] and link['current_for_review']


async def assert_original(s, employee_id, document_id, original, *, uploader_id=None, linker_id=None):
    wage_version, positions, content = original
    path = f'/api/v1/hr/employees/{employee_id}/legacy-payroll-document-links'
    response = await s.b.get(path, params=YEAR)
    assert response.status_code == 200, response.text
    item = next(item for item in response.json()['items'] if item['wage_version_id'] == wage_version.id)
    link, = item['links']
    assert link['document_id'] == str(document_id) and link['positions'] == positions
    assert link['created_by'] == (s.uid if linker_id is None else linker_id)
    assert link['integrity_verified'] and link['current_for_review']
    async with s.factory() as db:
        document = await db.get(PayrollSourceDocument, document_id)
        assert document.created_by == (s.uid if uploader_id is None else uploader_id)
        assert await original_bytes(db, document) == content


@pytest.mark.asyncio
async def test_specialist_adopts_system_only_and_keeps_the_original_review(adoption_api):
    s = adoption_api
    protected = await sources(s)
    submitted = await form(s, s.specialist)
    legacy = await s.specialist.post(s.review_path, params=YEAR, json=submitted)
    assert legacy.status_code == 201, legacy.text
    assert legacy.json()['payroll_integration'] is False
    old_review, = await saved_rows(s, s.eid)

    value = await read_review(s.specialist, s.review_path)
    assert value['adoption_available'] is True and value['external_months'] == []
    body = await adopt_form(s, s.specialist)
    changed_retry = await s.specialist.post(s.review_path, params=YEAR,
        json=dict(submitted, adopt_for_payroll=True))
    assert changed_retry.status_code == 409, changed_retry.text
    assert await saved_rows(s, s.eid) == [old_review]

    response = await s.specialist.post(s.review_path, params=YEAR, json=body)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result['payroll_integration'] is True and result['idempotent'] is False
    review = result['review']
    assert review['payroll_integration'] is True and review['created_by'] == s.uid
    assert review['months'] == [dict(period='2026-11', amount='0.00', wage_count=1)]
    assert review['previous_digest'] == old_review['digest']
    replay = await s.specialist.post(s.review_path, params=YEAR, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.json()['idempotent'] is True and replay.json()['id'] == review['id']
    assert replay.json()['payroll_integration'] is True

    independent = await read_review(s.b, s.review_path)
    assert independent['total'] == 2 and independent['expected_previous_digest'] == review['digest']
    current, historical = independent['items']
    assert current['id'] == review['id'] and current['payroll_integration'] is True
    assert historical['id'] == old_review['id'] and historical['payroll_integration'] is False
    original, adopted = await saved_rows(s, s.eid)
    assert original == old_review and adopted['created_by'] == s.uid
    assert await sources(s) == protected


@pytest.mark.asyncio
@pytest.mark.parametrize('kind, link_skipped_month', [('csv', False), ('xlsx', True)], ids=['csv', 'xlsx'])
async def test_external_original_only_fills_a_month_without_system_wages(adoption_api, kind, link_skipped_month):
    s = adoption_api
    employee_mapping, _ = await mapping(s)
    missing_month = await external_wage(s, employee_mapping, s.eid, period='2026-09', amount='150.00', kind=kind)
    skipped_month = await external_wage(s, employee_mapping, s.eid, period='2026-11', amount='75.00', kind=kind)
    document_id = await upload_original(s, missing_month, kind)
    await link_original(s, s.eid, missing_month, document_id)
    if link_skipped_month:
        skipped_document = await upload_original(s, skipped_month, kind, client=s.a, uploader_id=s.aid)
        await link_original(s, s.eid, skipped_month, skipped_document)

    old_payroll = await sources(s)
    old_external = await source_rows(s)
    rejected = await s.specialist.post(s.review_path, params=YEAR, json=await adopt_form(s, s.specialist))
    assert rejected.status_code == 409, rejected.text
    assert (await read_review(s.b, s.review_path))['total'] == 0
    assert await saved_rows(s, s.eid) == []
    assert await sources(s) == old_payroll and await source_rows(s) == old_external

    plan_id = await opening_plan(s, s.eid, '150.00')
    protected = await sources(s)
    value = await read_review(s.specialist, s.review_path)
    assert value['plan_id'] == plan_id and value['adoption_available'] is True
    assert value['external_documents_pending'] is False
    assert value['external_months'] == [
        dict(period='2026-09', amount='150.00', wage_count=1, source='external'),
        dict(period='2026-11', amount='0.00', wage_count=1, source='system_preferred'),
    ]
    response = await s.specialist.post(s.review_path, params=YEAR, json=await adopt_form(s, s.specialist))
    assert response.status_code == 201, response.text
    result = response.json()
    assert result['payroll_integration'] is True and result['review']['created_by'] == s.uid
    assert result['review']['opening']['paid_annual'] == '150.00'
    assert result['review']['months'] == [dict(period='2026-09', amount='150.00', wage_count=1),
        dict(period='2026-11', amount='0.00', wage_count=1)]
    recorded, = (await read_review(s.b, s.review_path))['items']
    assert recorded['id'] == result['id'] and recorded['payroll_integration'] is True
    assert await sources(s) == protected and await source_rows(s) == old_external
    await assert_original(s, s.eid, document_id, missing_month)
    if link_skipped_month:
        await assert_original(s, s.eid, skipped_document, skipped_month, uploader_id=s.aid)


@pytest.mark.asyncio
async def test_only_original_uploader_can_adopt_even_when_another_specialist_linked_it(adoption_api):
    s = adoption_api
    await opening_plan(s, s.eid, '150.00')
    employee_mapping, _ = await mapping(s)
    original = await external_wage(s, employee_mapping, s.eid, period='2026-09', amount='150.00', kind='csv')
    document_id = await upload_original(s, original, 'csv')
    peer, peer_id = await login_peer_specialist(s)
    await link_original(s, s.eid, original, document_id, client=peer, linker_id=peer_id)
    administrator = await s.a.get('/api/v1/auth/me')
    assert administrator.status_code == 200
    assert administrator.json()['user_id'] == s.aid != s.uid and administrator.json()['is_super']

    owner = await read_review(s.specialist, s.review_path)
    assert owner['status'] == 'REVIEW_REQUIRED'
    assert owner['can_save'] is True and owner['adoption_available'] is True and owner['configuration_token']
    body = await adopt_form(s, s.specialist)
    old_payroll, old_external = await sources(s), await source_rows(s)
    independent = await read_review(s.b, s.review_path)
    assert independent['total'] == 0
    assert s.b.cookies['session_id'] not in {peer.cookies['session_id'], s.a.cookies['session_id']}
    for client in (peer, s.a):
        value = await read_review(client, s.review_path)
        assert value['status'] == 'REVIEW_REQUIRED' and value['external_documents_pending'] is False
        assert value['can_save'] is False and value['adoption_available'] is False
        assert value['configuration_token'] is None
        refused = await client.post(s.review_path, params=YEAR, json=body)
        assert refused.status_code == 403, refused.text
        assert await read_review(s.b, s.review_path) == independent
        assert await read_review(s.specialist, s.review_path) == owner
        assert await saved_rows(s, s.eid) == []
        assert await sources(s) == old_payroll and await source_rows(s) == old_external
        await assert_original(s, s.eid, document_id, original, linker_id=peer_id)

    saved = await s.specialist.post(s.review_path, params=YEAR, json=body)
    assert saved.status_code == 201, saved.text
    record, = (await read_review(s.b, s.review_path))['items']
    assert record['id'] == saved.json()['id'] and record['created_by'] == s.uid
    assert record['payroll_integration'] is True
    assert await sources(s) == old_payroll and await source_rows(s) == old_external
    await assert_original(s, s.eid, document_id, original, linker_id=peer_id)


@pytest.mark.asyncio
async def test_external_only_requires_verified_original_then_can_be_adopted(adoption_api):
    s = adoption_api
    employee_id = s.native_api_other
    root = f'/api/v1/hr/employees/{employee_id}'
    paths = SimpleNamespace(review_path=f'{root}/annual-opening-sources/reviews',
        native_api_path=f'{root}/annual-opening-sources/native')
    salary = await s.a.get(f'{root}/salary-profiles')
    assert salary.status_code == 200, salary.text
    saved = await s.a.put(f'{root}/salary-profile', json=dict(
        expected_configuration_token=salary.json()['configuration_token'], effective_from='2026-01-01',
        monthly_salary=None, annual_salary='120000', annual_payout_mode='quarterly', monthly_payout_ratio='1'))
    assert saved.status_code == 200, saved.text
    await opening_plan(s, employee_id, '150.00')
    employee_mapping, _ = await mapping(s, target=employee_id)
    original = await external_wage(s, employee_mapping, employee_id, period='2026-11', amount='150.00', kind='csv')
    protected, old_external = await sources(s), await source_rows(s)

    pending = await read_review(s.specialist, paths.review_path)
    assert pending['status'] == 'PENDING_EXTERNAL_DOCUMENTS'
    assert pending['external_documents_pending'] is True and pending['adoption_available'] is False
    unavailable = await adopt_form(paths, s.specialist)
    assert unavailable['confirmations'] == [] and unavailable['expected_configuration_token'] is None
    unavailable['expected_configuration_token'] = '0' * 64
    rejected = await s.specialist.post(paths.review_path, params=YEAR, json=unavailable)
    assert rejected.status_code == 409, rejected.text
    independent = await read_review(s.b, paths.review_path)
    assert independent['total'] == 0 and independent['status'] == 'PENDING_EXTERNAL_DOCUMENTS'
    assert await saved_rows(s, employee_id) == []
    assert await sources(s) == protected and await source_rows(s) == old_external

    document_id = await upload_original(s, original, 'csv')
    await link_original(s, employee_id, original, document_id)
    ready = await read_review(s.specialist, paths.review_path)
    assert ready['adoption_available'] is True and ready['external_documents_pending'] is False
    assert ready['external_months'] == [dict(period='2026-11', amount='150.00', wage_count=1, source='external')]
    body = await adopt_form(paths, s.specialist)
    assert body['confirmations'] == []
    response = await s.specialist.post(paths.review_path, params=YEAR, json=body)
    assert response.status_code == 201, response.text
    assert response.json()['payroll_integration'] is True
    review, = (await read_review(s.b, paths.review_path))['items']
    assert review['id'] == response.json()['id'] and review['created_by'] == s.uid
    assert review['payroll_integration'] is True and review['opening']['paid_annual'] == '150.00'
    assert await sources(s) == protected and await source_rows(s) == old_external
    await assert_original(s, employee_id, document_id, original)


@pytest.mark.asyncio
async def test_stale_adoption_is_rejected_after_a_real_system_wage_adjustment(adoption_api):
    s = adoption_api
    body = await adopt_form(s, s.specialist)
    detail_id = body['confirmations'][0]['detail_id']
    adjustment = await s.a.post(f'/api/v1/payroll/details/{detail_id}/adjustments', json=dict(
        adjust_type='supplement', amount='20', reason='已打开核对时由另一经办人调整合成原工资'))
    assert adjustment.status_code == 201, adjustment.text
    protected = await sources(s)
    assert (await read_review(s.b, s.review_path))['native_read_revision'] != body['native_read_revision']
    response = await s.specialist.post(s.review_path, params=YEAR, json=body)
    assert response.status_code == 409, response.text
    assert (await read_review(s.b, s.review_path))['total'] == 0
    assert await saved_rows(s, s.eid) == [] and await sources(s) == protected


@pytest.mark.asyncio
@pytest.mark.parametrize('mode, expected', [('no_write', 403), ('outside', 404)])
async def test_adoption_rejects_missing_write_permission_or_employee_scope(adoption_api, mode, expected):
    s = adoption_api
    body = await adopt_form(s, s.specialist)
    denied = await writer(s, mode)
    protected = await sources(s)
    response = await denied.post(s.review_path, params=YEAR, json=body)
    assert response.status_code == expected, response.text
    assert (await read_review(s.b, s.review_path))['total'] == 0
    assert await saved_rows(s, s.eid) == [] and await sources(s) == protected
