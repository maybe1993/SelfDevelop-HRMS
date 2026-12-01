"""真实外部工资、实际保管文件与新关联历史；不使用公司工资文件。"""
import asyncio
from copy import deepcopy
import csv
import io
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.legacy_payroll import LegacyPayrollEmployee, LegacyPayrollWage, LegacyPayrollWageVersion
from app.models.legacy_payroll_document import LegacyPayrollDocumentCell, LegacyPayrollDocumentLink
from app.models.payroll_source_document import PayrollSourceBlob, PayrollSourceDocument
from app.models.system import Employee
from app.services import legacy_payroll_document_links as links
from app.services import legacy_payroll_sources as legacy
from app.services.payroll_source_documents import original_bytes, store_original
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_legacy_payroll_sources import external_sources, mapping, payload, wage, source_rows, protected  # noqa: F401


@pytest_asyncio.fixture
async def custody_sources(external_sources):
    s = external_sources
    s.link_documents = []
    try:
        yield s
    finally:
        async with s.factory() as db:
            roots = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(select(
                LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))))
            await db.execute(delete(LegacyPayrollDocumentCell).where(LegacyPayrollDocumentCell.wage_id.in_(roots)))
            history = list((await db.scalars(select(LegacyPayrollDocumentLink).where(
                LegacyPayrollDocumentLink.wage_id.in_(roots)).order_by(LegacyPayrollDocumentLink.id.desc()))).all())
            for row in history:
                await db.delete(row); await db.flush()
            hashes = list((await db.scalars(select(PayrollSourceDocument.blob_digest).where(
                PayrollSourceDocument.id.in_(s.link_documents)))).all())
            await db.execute(delete(PayrollSourceDocument).where(PayrollSourceDocument.id.in_(s.link_documents)))
            await db.execute(delete(PayrollSourceBlob).where(PayrollSourceBlob.digest.in_(hashes),
                ~PayrollSourceBlob.digest.in_(select(PayrollSourceDocument.blob_digest))))
            await db.commit()


def anchors(row=2, sheet=0, number_kind='original'):
    return dict(sheet_index=sheet, row=row, employee_number_kind=number_kind,
        employee_number_coordinate=f'A{row}', period_coordinate=f'B{row}')


def file_and_positions(data, *, kind='csv', number='ORIGINAL-E1', number_kind='original',
        split=False, change=None):
    headers = ['工号', '工资月份', '应发工资', '实发工资', '个人所得税', '个人社保', '个人公积金']
    values = [number, data['period'], data['gross_income'], data['net_paid'],
        data['income_tax'], data['si_employee'], data['hf_employee']]
    positions = dict(wage=dict(**anchors(number_kind=number_kind), amounts={
        key: dict(coordinate=f'{column}2', label_coordinate=f'{column}1')
        for key, column in [('gross_income', 'C'), ('net_paid', 'D'), ('income_tax', 'E'),
            ('si_employee', 'F'), ('hf_employee', 'G')]}), items=[])
    if split:
        item_rows = [['工号', '工资月份', '原项目编号', '项目名称', '原金额']]
        for row, item in enumerate(data['income_items'], 2):
            item_rows.append([number, data['period'], item['original_item_id'], item['label'], item['amount']])
            positions['items'].append(dict(**anchors(row=row, sheet=1, number_kind=number_kind),
                item_key=item['item_key'], original_item_id=item['original_item_id'],
                identity_kind='original_item_id', identity_coordinate=f'C{row}', amount_coordinate=f'E{row}'))
        sheets = [[headers, values], item_rows]
    else:
        for index, item in enumerate(data['income_items'], 7):
            column = chr(65 + index)
            headers.append(item['label']); values.append(item['amount'])
            positions['items'].append(dict(**anchors(number_kind=number_kind), item_key=item['item_key'],
                original_item_id=item['original_item_id'], identity_kind='label',
                identity_coordinate=f'{column}1', amount_coordinate=f'{column}2'))
        sheets = [[headers, values]]
    if change:
        change(sheets, positions)
    output = io.BytesIO()
    if kind == 'csv':
        assert not split
        text = io.StringIO(newline=''); csv.writer(text).writerows(sheets[0])
        return text.getvalue().encode('utf-8-sig'), positions
    if kind == 'xlsx':
        from openpyxl import Workbook
        book = Workbook(); book.remove(book.active)
        for index, rows in enumerate(sheets):
            sheet = book.create_sheet('工资表' if index == 0 else '原收入明细')
            for row in rows:
                sheet.append(row)
            if index:
                sheet.sheet_state = 'hidden'
        book.save(output); book.close()
    else:
        from xlwt import Workbook
        book = Workbook()
        for index, rows in enumerate(sheets):
            sheet = book.add_sheet('工资表' if index == 0 else '原收入明细')
            for row, values in enumerate(rows):
                for column, value in enumerate(values):
                    sheet.write(row, column, value)
            if index:
                sheet.visibility = 1
        book.save(output)
    return output.getvalue(), positions


async def keep(s, body, kind='csv'):
    async with s.factory() as db:
        document, replay = await store_original(db, filename='合成原工资.' + kind, content=body,
            actor_id=s.aid, request_key=uuid4())
        assert not replay
        await db.commit(); s.link_documents.append(document.id)
        return document


async def setup(s, *, data=None, kind='csv', number='ORIGINAL-E1', number_kind='original', split=False, change=None):
    data = payload() if data is None else data
    body, positions = file_and_positions(data, kind=kind, number=number,
        number_kind=number_kind, split=split, change=change)
    employee_mapping, _ = await mapping(s)
    source, _ = await wage(s, employee_mapping, data=data, content=body)
    document = await keep(s, body, kind)
    return source, document, positions, body, employee_mapping


async def attach(s, source, document, positions, *, request_key=None, reason='逐项核对合成原件和旧工资后建立关联', previous=None, commit=True):
    async with s.factory() as db:
        result = await links.link_external_wage_document(db, wage_version_id=source.id,
            expected_wage_digest=source.digest, document_id=document.id, positions=positions,
            actor_id=s.aid, request_key=request_key or uuid4().hex, reason=reason,
            expected_previous_digest=previous)
        if commit:
            await db.commit()
        else:
            primary_id = result[0].id
            await db.rollback()
            return primary_id, result[1]
        return result


async def history(s, source):
    async with s.factory() as db:
        value = await links.external_wage_document_history(db, wage_version_id=source.id)
        assert not db.new and not db.dirty and not db.deleted
        return value


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,split', [('csv', False), ('xlsx', False), ('xls', False), ('xlsx', True), ('xls', True)])
async def test_actual_stored_original_and_every_income_item_roundtrip_without_rewriting_old_wages(custody_sources, kind, split):
    s = custody_sources
    source, document, positions, body, _ = await setup(s, kind=kind, split=split)
    before = await source_rows(s)
    original_payroll = await protected(s)
    result, replay = await attach(s, source, document, positions)
    assert not replay and result.version == 1
    value = await history(s, source)
    assert value['current_for_review'] and value['versions'][0]['status'] == 'LINKED'
    assert value['versions'][0]['integrity_verified']
    assert value['versions'][0]['document_id'] == str(document.id)
    assert value['versions'][0]['document_digest'] == source.snapshot['document']['digest']
    assert {item['item_key'] for item in result.positions['items']} == {'regular', 'annual'}
    if split:
        assert all(item['sheet_index'] == 1 for item in result.positions['items'])
    async with s.factory() as db:
        assert await original_bytes(db, await db.get(PayrollSourceDocument, document.id)) == body
    assert await source_rows(s) == before and await protected(s) == original_payroll


@pytest.mark.asyncio
@pytest.mark.parametrize('no_annual', [False, True])
async def test_explicit_zero_annual_item_and_explicit_no_annual_wage_are_both_linked_completely(custody_sources, no_annual):
    s = custody_sources
    data = payload('0.00')
    if no_annual:
        data['income_items'] = data['income_items'][:1]
        data['no_annual_income'] = True
    source, document, positions, _, _ = await setup(s, data=data)
    result, _ = await attach(s, source, document, positions)
    assert (await history(s, source))['current_for_review']
    assert len(result.positions['items']) == (1 if no_annual else 2)
    assert source.annual_income == 0 and source.snapshot['no_annual_income'] is no_annual


@pytest.mark.asyncio
async def test_system_employee_number_is_explicit_and_does_not_replace_original_mapping(custody_sources):
    s = custody_sources
    async with s.factory() as db:
        number = (await db.get(Employee, s.eid)).employee_no
    source, document, positions, _, _ = await setup(s, number=number, number_kind='system')
    result, _ = await attach(s, source, document, positions)
    assert result.evidence['system_employee_number'] == number
    assert result.evidence['original_employee_key'] == 'ORIGINAL-E1'
    assert (await history(s, source))['current_for_review']


@pytest.mark.asyncio
async def test_original_summary_without_document_link_is_not_reported_as_original_in_custody(custody_sources):
    s = custody_sources
    source, _, _, _, _ = await setup(s)
    value = await history(s, source)
    assert value['versions'] == [] and not value['current_for_review']
    assert '尚未' in value['message']


@pytest.mark.asyncio
async def test_retry_is_idempotent_and_correction_keeps_prior_link_original_source_and_actor(custody_sources):
    s = custody_sources
    source, document, positions, body, _ = await setup(s)
    request = uuid4().hex
    first, replay = await attach(s, source, document, positions, request_key=request)
    assert not replay
    again, replay = await attach(s, source, document, positions, request_key=request)
    assert replay and again.id == first.id
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='处理编号'):
        await attach(s, source, document, positions, request_key=request, reason='换成另一项内容')
    old = deepcopy(links._values(first))
    second_document = await keep(s, body)
    second, replay = await attach(s, source, second_document, positions, previous=first.digest, reason='重新核对并改选同一原件的保管登记')
    assert not replay and second.version == 2 and second.previous_digest == first.digest
    value = await history(s, source)
    assert [row['status'] for row in value['versions']] == ['HISTORY', 'LINKED']
    assert all(row['integrity_verified'] for row in value['versions'])
    async with s.factory() as db:
        assert links._values(await db.get(LegacyPayrollDocumentLink, first.id)) == old


@pytest.mark.asyncio
async def test_wrong_source_digest_and_different_original_bytes_preserve_stored_files_without_link(custody_sources):
    s = custody_sources
    source, document, positions, _, _ = await setup(s)
    async with s.factory() as db:
        with pytest.raises(links.LegacyPayrollDocumentLinkError, match='核对资料已变化'):
            await links.link_external_wage_document(db, wage_version_id=source.id, expected_wage_digest='0' * 64,
                document_id=document.id, positions=positions, actor_id=s.aid, request_key=uuid4().hex, reason='合成错误摘要')
    other_body, _ = file_and_positions(payload('175.00'))
    other = await keep(s, other_body)
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='内容与旧工资'):
        await attach(s, source, other, positions)
    assert (await history(s, source))['versions'] == []
    async with s.factory() as db:
        assert await original_bytes(db, await db.get(PayrollSourceDocument, other.id)) == other_body


@pytest.mark.asyncio
@pytest.mark.parametrize('column,value', [(0, 'ANOTHER-E'), (1, '2026-10'), (2, '1001'), (3, '978'),
    (4, '6'), (5, '11'), (6, '9'), (8, '151')])
async def test_actual_employee_period_total_tax_or_item_mismatch_remains_unlinked(custody_sources, column, value):
    s = custody_sources
    def change(sheets, positions):
        sheets[0][1][column] = value
    source, document, positions, _, _ = await setup(s, change=change)
    before = await source_rows(s)
    with pytest.raises(links.LegacyPayrollDocumentLinkError):
        await attach(s, source, document, positions)
    assert not (await history(s, source))['current_for_review']
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_formula_instead_of_original_amount_is_never_verified_from_cache(custody_sources):
    s = custody_sources
    def formula(sheets, positions):
        sheets[0][1][8] = '=100+50'
    source, document, positions, _, _ = await setup(s, kind='xlsx', change=formula)
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='公式|可靠原细项'):
        await attach(s, source, document, positions)
    assert (await history(s, source))['versions'] == []


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['missing_item', 'wrong_item_id', 'wrong_header', 'different_employee_row', 'invalid_coordinate'])
async def test_each_original_project_and_actual_coordinate_must_match(custody_sources, change):
    s = custody_sources
    source, document, positions, _, _ = await setup(s)
    if change == 'missing_item':
        positions['items'].pop()
    elif change == 'wrong_item_id':
        positions['items'][0]['original_item_id'] = 'ANOTHER-ITEM'
    elif change == 'wrong_header':
        positions['wage']['amounts']['gross_income']['label_coordinate'] = 'D1'
    elif change == 'different_employee_row':
        positions['items'][0]['employee_number_coordinate'] = 'A1'
    else:
        positions['items'][0]['amount_coordinate'] = ['H2']
    with pytest.raises(links.LegacyPayrollDocumentLinkError):
        await attach(s, source, document, positions)
    assert (await history(s, source))['versions'] == []


@pytest.mark.asyncio
async def test_two_different_projects_cannot_reuse_one_identical_amount_cell(custody_sources):
    s = custody_sources
    def change(sheets, positions):
        sheets[0][0].extend(['原年度项目编号', '原普通项目编号'])
        sheets[0][1].extend(['annual', 'regular'])
        for item in positions['items']:
            item['identity_kind'] = 'original_item_id'
            item['identity_coordinate'] = 'J2' if item['item_key'] == 'annual' else 'K2'
            item['amount_coordinate'] = 'H2'
    source, document, positions, _, _ = await setup(s, data=payload('850.00'), change=change)
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='重复采用'):
        await attach(s, source, document, positions)


@pytest.mark.asyncio
async def test_same_file_amount_cannot_be_relabelled_as_another_wage_or_registration(custody_sources):
    s = custody_sources
    source, document, positions, body, employee_mapping = await setup(s)
    await attach(s, source, document, positions)
    duplicate, _ = await wage(s, employee_mapping, content=body, wage_key='ANOTHER-PAY', locator='文字不同但同一实际行')
    second_document = await keep(s, body)
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='另一份原工资|重复关联'):
        await attach(s, duplicate, second_document, positions)
    assert (await history(s, duplicate))['versions'] == []
    assert (await history(s, source))['current_for_review']


@pytest.mark.asyncio
async def test_valid_new_source_does_not_rewrite_old_document_link_history(custody_sources):
    s = custody_sources
    source, document, positions, _, employee_mapping = await setup(s)
    await attach(s, source, document, positions)
    before = deepcopy((await history(s, source))['versions'][0])
    new_body, new_positions = file_and_positions(payload('175.00'))
    new_source, _ = await wage(s, employee_mapping, data=payload('175.00'), content=new_body, expected=source.digest)
    new_document = await keep(s, new_body)
    await attach(s, new_source, new_document, new_positions)
    old = (await history(s, source))['versions'][0]
    assert old['integrity_verified'] and not old['current_for_review'] and old['status'] == 'HISTORY'
    for key in ('id', 'digest', 'positions', 'created_by', 'created_at', 'document_digest'):
        assert old[key] == before[key]
    assert (await history(s, new_source))['current_for_review']


@pytest.mark.asyncio
async def test_missing_or_modified_blob_does_not_become_verified_from_stored_digest(custody_sources):
    s = custody_sources
    source, document, positions, body, _ = await setup(s)
    await attach(s, source, document, positions)
    async with s.factory() as db:
        blob = await db.get(PayrollSourceBlob, document.blob_digest)
        blob.content = body.replace(b'150.00', b'151.00')
        await db.commit()
    try:
        value = await history(s, source)
        assert not value['current_for_review'] and value['versions'][0]['status'] == 'NEEDS_REVIEW'
        assert not value['versions'][0]['integrity_verified']
    finally:
        async with s.factory() as db:
            blob = await db.get(PayrollSourceBlob, document.blob_digest); blob.content = body
            await db.commit()
    assert (await history(s, source))['current_for_review']


@pytest.mark.asyncio
async def test_missing_position_owner_is_not_silently_recreated_as_another_wage(custody_sources):
    s = custody_sources
    source, document, positions, _, _ = await setup(s)
    await attach(s, source, document, positions)
    async with s.factory() as db:
        await db.execute(delete(LegacyPayrollDocumentCell).where(LegacyPayrollDocumentCell.document_digest == document.blob_digest))
        await db.commit()
    value = await history(s, source)
    assert not value['current_for_review'] and value['versions'][0]['status'] == 'NEEDS_REVIEW'
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='缺少核对记录'):
        await attach(s, source, document, positions, previous=value['versions'][0]['digest'])


@pytest.mark.asyncio
async def test_direct_maintenance_change_to_link_is_rejected_by_history_signature(custody_sources):
    s = custody_sources
    source, document, positions, _, _ = await setup(s)
    link, _ = await attach(s, source, document, positions)
    async with s.factory() as db:
        row = await db.get(LegacyPayrollDocumentLink, link.id)
        row.reason = '合成维护注入：未沿更正流程直接改写'
        await db.commit()
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='历史无法完整核对'):
        await history(s, source)


@pytest.mark.asyncio
async def test_old_signed_but_incomplete_item_fixture_gives_review_message_instead_of_key_error(custody_sources):
    s = custody_sources
    source, document, positions, _, _ = await setup(s)
    # 明确构造待核对旧资料，非正常API保存成功；不改公司旧工资或业务断言。
    async with s.factory() as db:
        row = await db.get(LegacyPayrollWageVersion, source.id)
        root = await db.get(LegacyPayrollWage, row.wage_id)
        employee_mapping = await db.get(LegacyPayrollEmployee, root.mapping_id)
        snapshot = deepcopy(row.snapshot)
        snapshot['original_income']['items'][0].pop('label')
        row.snapshot = snapshot
        row.digest = legacy.signed(legacy._wage_values(root, employee_mapping, row))
        await db.commit()
        source = row
    with pytest.raises(links.LegacyPayrollDocumentLinkError, match='收入或税费细项'):
        await attach(s, source, document, positions)


@pytest.mark.asyncio
async def test_caller_rollback_preserves_custody_and_source_but_removes_new_link_and_claims(custody_sources):
    s = custody_sources
    source, document, positions, body, _ = await setup(s)
    before = await source_rows(s)
    primary_id, replay = await attach(s, source, document, positions, commit=False)
    assert not replay
    assert (await history(s, source))['versions'] == []
    async with s.factory() as db:
        assert await db.get(LegacyPayrollDocumentLink, primary_id) is None
        assert await original_bytes(db, await db.get(PayrollSourceDocument, document.id)) == body
        assert list((await db.scalars(select(LegacyPayrollDocumentCell).where(
            LegacyPayrollDocumentCell.document_digest == document.blob_digest))).all()) == []
    assert await source_rows(s) == before


@pytest.mark.asyncio
async def test_concurrent_same_request_returns_one_link_and_one_replay(custody_sources):
    s = custody_sources
    source, document, positions, _, _ = await setup(s)
    key = uuid4().hex
    left, right = await asyncio.gather(attach(s, source, document, positions, request_key=key),
        attach(s, source, document, positions, request_key=key))
    assert left[0].id == right[0].id and {left[1], right[1]} == {True, False}
    assert len((await history(s, source))['versions']) == 1


@pytest.mark.asyncio
async def test_registered_monthly_sources_are_reread_as_complete_list_not_only_the_already_linked_wage(custody_sources):
    s = custody_sources
    source, document, positions, _, employee_mapping = await setup(s)
    await attach(s, source, document, positions)
    data = payload(period='2026-10')
    body, next_positions = file_and_positions(data)
    second, _ = await wage(s, employee_mapping, data=data, content=body, wage_key='PAY-10')
    second_document = await keep(s, body)
    async with s.factory() as db:
        value = await links.external_document_statuses_for_review(db, employee_id=s.eid, year=2026, through_period='2026-11')
    assert value['source_count'] == 2 and not value['all_registered_sources_linked']
    assert not value['proves_full_annual_inventory'] and not value['creates_native_payroll']
    assert {row['source_reference']['version_id'] for row in value['sources']} == {source.id, second.id}
    await attach(s, second, second_document, next_positions)
    async with s.factory() as db:
        ready = await links.external_document_statuses_for_review(db, employee_id=s.eid, year=2026, through_period='2026-11')
    assert ready['source_count'] == 2 and ready['all_registered_sources_linked']
    assert not ready['proves_full_annual_inventory']
