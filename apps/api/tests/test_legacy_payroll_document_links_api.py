"""已有外部逐月工资补原件位置：日常办理、正常角色显示和历史并存。"""
from copy import deepcopy
import csv
import io
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.system import Employee
from tests.rbac_client import patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_legacy_payroll_sources import external_sources, mapping, payload, wage, source_rows, protected  # noqa: F401
from tests.test_legacy_payroll_document_links import custody_sources, file_and_positions  # noqa: F401
from tests.test_payroll_source_documents_api import role_client


READ = ['payroll:read', 'payroll:document_read']
WRITE = [*READ, 'salary:write', 'payroll:document_register']
FORBIDDEN = {'snapshot', 'evidence', 'original_name', 'content', 'tax_reference', 'mapping_reference',
    'review_reference', 'document_reference', 'formula', 'cached_value', 'blob_digest', 'original_employee_key'}


@pytest_asyncio.fixture
async def ordinary_link_api(custody_sources):
    s = custody_sources
    s.admin = s.a
    linked = await patch_user(s.admin, s.uid, dict(employee_id=s.eid))
    assert linked.status_code == 200
    async with s.factory() as db:
        person = await db.get(Employee, s.eid)
        s.link_employee_number = person.employee_no
    try:
        s.link_worker = await ordinary_role(s, WRITE)
        s.link_mapping, _ = await mapping(s)
        s.link_original_payroll = await protected(s)
        yield s
    finally:
        assert (await patch_user(s.admin, s.uid, dict(clear_employee=True))).status_code == 200


async def ordinary_role(s, permissions):
    client = await role_client(s, permissions=permissions, scope='self')
    me = await client.get('/api/v1/auth/me')
    assert me.status_code == 200 and client.cookies.get('session_id')
    assert not me.json()['is_super'] and me.json()['employee_id'] == s.eid
    assert set(me.json()['permissions']) == set(permissions)
    return client


def path(s):
    return f'/api/v1/hr/employees/{s.eid}/legacy-payroll-document-links'


async def register(s, body):
    response = await s.link_worker.post('/api/v1/payroll/source-documents',
        data=dict(request_key=str(uuid4())), files={'file': ('合成原工资.csv', body, 'text/csv')})
    assert response.status_code == 201
    document_id = UUID(response.json()['document_id'])
    s.link_documents.append(document_id)
    return document_id


async def original(s, *, period='2026-11', annual='150.00', key='PAY-NOV', previous=None):
    data = payload(annual, period=period)
    # 正常中文工资项目，金额仍由既有0057规则保存，不在关联API中申报。
    data['income_items'][0]['label'] = '基本工资'
    data['income_items'][1]['label'] = '年度款'
    body, positions = file_and_positions(data, number=s.link_employee_number, number_kind='system')
    positions['items'].sort(key=lambda item: item['item_key'])
    source, _ = await wage(s, s.link_mapping, data=data, content=body, wage_key=key,
        locator=f'{period}/本文件第2行/{key}', expected=previous)
    document = await register(s, body)
    return source, document, positions, body


async def read(s, *, client=None, **query):
    response = await (client or s.link_worker).get(path(s), params=dict(year=2026, **query))
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'private, no-store'
    value = response.json()
    assert value['employee_id'] == s.eid and value['year'] == 2026 and not value['payroll_integration']
    assert not (FORBIDDEN & all_keys(value))
    return value


def all_keys(value):
    if isinstance(value, dict):
        return set(value) | set().union(*(all_keys(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(all_keys(item) for item in value))
    return set()


def create_body(source, document, positions, *, previous=None, key=None, reason='正常核对本月原件和实际工作表位置'):
    return dict(wage_version_id=source.id, expected_wage_digest=source.digest, document_id=str(document),
        positions=positions, request_key=key or uuid4().hex, reason=reason, expected_previous_digest=previous)


async def save(s, body):
    response = await s.link_worker.post(path(s), params=dict(year=2026), json=body)
    assert response.status_code == 201
    assert response.headers['cache-control'] == 'private, no-store'
    value = response.json()
    assert not value['payroll_integration'] and value['link']['id'] == value['id']
    assert not (FORBIDDEN & all_keys(value))
    return value


@pytest.mark.asyncio
async def test_normal_salary_operator_registers_reads_and_retries_one_month_without_rewriting_originals(ordinary_link_api):
    s = ordinary_link_api
    source, document, positions, _ = await original(s)
    old_sources = await source_rows(s)
    first = await read(s, month=11)
    assert first['can_link'] and first['can_register_originals'] and first['total'] == 1
    item, = first['items']
    assert item['source_complete'] and item['can_link'] and item['status'] == 'UNLINKED'
    assert item['period'] == '2026-11' and item['wage_version_id'] == source.id
    assert item['source_digest'] == source.digest and item['expected_previous_digest'] is None
    assert item['amounts'] == dict(gross_income='1000.00', net_paid='977.00', income_tax='5.00', si_employee='10.00', hf_employee='8.00')
    assert {row['item_key'] for row in item['income_items']} == {'annual', 'regular'}
    body = create_body(source, document, positions)
    saved = await save(s, body)
    assert not saved['idempotent'] and saved['link']['status'] == 'LINKED'
    assert saved['link']['integrity_verified'] and saved['link']['current_for_review']
    assert saved['link']['positions'] == positions
    assert saved['link']['document_id'] == str(document) and saved['link']['created_by'] == s.uid
    again = await save(s, body)
    assert again['idempotent'] and again['id'] == saved['id']
    current = (await read(s, month=11))['items'][0]
    assert len(current['links']) == 1 and current['links'][0] == saved['link']
    assert current['expected_previous_digest'] == saved['link']['digest']
    assert await source_rows(s) == old_sources and await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_normal_readonly_role_sees_saved_month_and_no_registration_or_correction_action(ordinary_link_api):
    s = ordinary_link_api
    source, document, positions, _ = await original(s)
    saved = await save(s, create_body(source, document, positions))
    old_sources = await source_rows(s)
    reader = await ordinary_role(s, READ)
    value = await read(s, client=reader, month=11)
    assert not value['can_link'] and not value['can_register_originals']
    item, = value['items']
    assert not item['can_link'] and item['links'] == [saved['link']]
    assert item['amounts']['gross_income'] == '1000.00'
    assert await source_rows(s) == old_sources and await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_normal_original_registration_role_does_not_show_salary_correction_action(ordinary_link_api):
    s = ordinary_link_api
    await original(s)
    reader = await ordinary_role(s, [*READ, 'payroll:document_register'])
    value = await read(s, client=reader)
    assert value['month'] is None and value['can_register_originals'] and not value['can_link']
    assert value['total'] == 1 and not value['items'][0]['can_link']
    assert await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_two_months_each_keep_their_own_original_and_working_positions(ordinary_link_api):
    s = ordinary_link_api
    originals = [await original(s), await original(s, period='2026-12', annual='175.00', key='PAY-DEC')]
    saved_ids = {}
    for source, document, positions, _ in originals:
        result = await save(s, create_body(source, document, positions))
        saved_ids[source.period] = result['id']
    value = await read(s)
    assert value['month'] is None and value['total'] == 2
    assert [row['period'] for row in value['items']] == ['2026-11', '2026-12']
    for month in (11, 12):
        item, = (await read(s, month=month))['items']
        assert item['links'][0]['id'] == saved_ids[f'2026-{month:02d}'] and item['status'] == 'LINKED'
    assert await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_distinct_wages_in_same_month_coexist_and_normal_pagination_keeps_both(ordinary_link_api):
    s = ordinary_link_api
    for annual, key in [('150.00', 'PAY-NOV-ONE'), ('75.00', 'PAY-NOV-TWO')]:
        source, document, positions, _ = await original(s, annual=annual, key=key)
        await save(s, create_body(source, document, positions))
    first, second = await read(s, month=11, page=1, page_size=1), await read(s, month=11, page=2, page_size=1)
    assert first['total'] == second['total'] == 2
    one, two = first['items'][0], second['items'][0]
    assert one['wage_id'] != two['wage_id'] and one['original_wage_key'] != two['original_wage_key']
    assert one['status'] == two['status'] == 'LINKED'
    assert await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_one_registered_monthly_file_can_link_two_distinct_wages_at_their_actual_rows(ordinary_link_api):
    s = ordinary_link_api
    data_rows, locations, payloads = [], [], []
    for annual in ('150.00', '75.00'):
        data = payload(annual, period='2026-11')
        data['income_items'][0]['label'], data['income_items'][1]['label'] = '基本工资', '年度款'
        body, positions = file_and_positions(data, number=s.link_employee_number, number_kind='system')
        rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'))))
        if not data_rows:
            data_rows.append(rows[0])
        data_rows.append(rows[1]); locations.append(positions); payloads.append(data)
    output = io.StringIO(newline=''); csv.writer(output).writerows(data_rows)
    body = output.getvalue().encode('utf-8-sig')
    document = await register(s, body)
    for row, data, positions in zip((2, 3), payloads, locations):
        for anchor in [positions['wage'], *positions['items']]:
            anchor.update(row=row, employee_number_coordinate=f'A{row}', period_coordinate=f'B{row}')
        for value in positions['wage']['amounts'].values():
            value['coordinate'] = value['coordinate'][:-1] + str(row)
        for item in positions['items']:
            item['amount_coordinate'] = item['amount_coordinate'][:-1] + str(row)
        positions['items'].sort(key=lambda item: item['item_key'])
        source, _ = await wage(s, s.link_mapping, data=data, content=body,
            wage_key=f'PAY-NOV-{row}', locator=f'原件第{row}行')
        await save(s, create_body(source, document, positions))
    value = await read(s, month=11)
    assert value['total'] == 2
    assert [item['links'][0]['positions']['wage']['row'] for item in value['items']] == [2, 3]
    assert {item['links'][0]['document_id'] for item in value['items']} == {str(document)}
    assert all(item['status'] == 'LINKED' for item in value['items'])
    assert await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_correction_appends_another_registration_and_keeps_first_link_and_source_fields(ordinary_link_api):
    s = ordinary_link_api
    source, document, positions, body = await original(s)
    first = await save(s, create_body(source, document, positions))
    old_link = deepcopy(first['link'])
    old_sources = await source_rows(s)
    second_document = await register(s, body)
    previous = (await read(s, month=11))['items'][0]['expected_previous_digest']
    second = await save(s, create_body(source, second_document, positions, previous=previous,
        reason='重新核对后改选同一原件的本次保管登记'))
    item, = (await read(s, month=11))['items']
    assert len(item['links']) == 2 and [row['status'] for row in item['links']] == ['HISTORY', 'LINKED']
    assert item['links'][1] == second['link'] and second['link']['version'] == 2
    assert second['link']['previous_digest'] == old_link['digest']
    for key in ('id', 'digest', 'document_id', 'positions', 'created_by', 'created_at', 'reason'):
        assert item['links'][0][key] == old_link[key]
    assert item['links'][0]['integrity_verified'] and not item['links'][0]['current_for_review']
    assert await source_rows(s) == old_sources and await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_normal_existing_source_revision_keeps_old_source_and_link_readable(ordinary_link_api):
    s = ordinary_link_api
    first_source, document, positions, _ = await original(s)
    first_link = await save(s, create_body(first_source, document, positions))
    second_source, document, positions, _ = await original(s, annual='175.00', previous=first_source.digest)
    second_link = await save(s, create_body(second_source, document, positions))
    value = await read(s, month=11)
    assert value['total'] == 2
    old, current = value['items']
    assert old['wage_id'] == current['wage_id'] and old['source_version'] == 1 and current['source_version'] == 2
    assert not old['source_current'] and current['source_current']
    assert old['amounts']['gross_income'] == '1000.00' and current['amounts']['gross_income'] == '1025.00'
    assert old['links'][0]['id'] == first_link['id'] and old['links'][0]['integrity_verified']
    assert old['status'] == 'HISTORY' and current['status'] == 'LINKED'
    assert current['links'][0] == second_link['link']
    assert await protected(s) == s.link_original_payroll


@pytest.mark.asyncio
async def test_salary_operator_can_complete_old_version_filing_while_current_source_keeps_its_link(ordinary_link_api):
    s = ordinary_link_api
    old_source, old_document, old_positions, _ = await original(s)
    current_source, document, positions, _ = await original(s, annual='175.00', previous=old_source.digest)
    current_link = await save(s, create_body(current_source, document, positions))
    before = await read(s, month=11)
    assert before['items'][0]['can_link'] and not before['items'][0]['source_current']
    filed = await save(s, create_body(old_source, old_document, old_positions,
        reason='补齐这份旧来源当时的原件位置，保留新旧记录'))
    assert filed['link']['status'] == 'HISTORY' and filed['link']['integrity_verified']
    assert not filed['link']['current_for_review']
    after = await read(s, month=11)
    assert after['items'][0]['links'][0] == filed['link']
    assert after['items'][1]['links'][0] == current_link['link']
    assert after['items'][1]['status'] == 'LINKED'
    assert await protected(s) == s.link_original_payroll
