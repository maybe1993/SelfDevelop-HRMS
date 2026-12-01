"""按已核行和单元格分别核对，不以整件未核清阻挡可控部分。"""
import pytest

from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_document_scope import document_people, csv_document, workbook, review  # noqa: F401
from tests.test_payroll_document_reader import pack


@pytest.mark.asyncio
async def test_real_employee_association_and_each_cell_requirement_are_independent(document_people):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s))
    row = result['rows'][1]
    assert row['row_association_complete'] and row['row_complete']
    assert row['cell_content_requirements'] == {
        'A2': [], 'B2': [], 'C2': [],
        'D2': [dict(code='payroll:view_amount', context='payroll')],
        'E2': [dict(code='insurance:view_base', context='insurance')],
    }
    assert not result['rows'][0]['row_association_complete']


@pytest.mark.asyncio
async def test_unknown_extra_column_does_not_change_known_employee_or_known_cells(document_people):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s, extra_header='尚未核对内容', extra_value='另一人资料'))
    assert not result['row_scope_complete'] and not result['original_scope_complete']
    for row in result['rows'][1:]:
        assert row['row_association_complete'] and not row['row_complete']
        assert len(row['allowed_coordinates']) == 5
        assert 'F' + str(row['row']) not in row['cell_content_requirements']
        assert set(row['cell_content_requirements']) == set(row['allowed_coordinates'])


@pytest.mark.asyncio
async def test_unknown_other_row_does_not_hide_real_employee_row(document_people):
    s = document_people
    content = csv_document(s).decode('utf-8-sig').replace(s.people[1]['employee_no'], 'unknown-employee').encode('utf-8-sig')
    result = await review(s, 'a.csv', content)
    assert not result['row_scope_complete']
    assert result['rows'][1]['row_association_complete']
    assert result['rows'][1]['allowed_coordinates'] == ['A2', 'B2', 'C2', 'D2', 'E2']
    assert not result['rows'][2]['row_association_complete']
    assert result['rows'][2]['allowed_coordinates'] == []
    assert result['rows'][2]['cell_content_requirements'] == {}


@pytest.mark.asyncio
async def test_name_and_number_conflict_block_all_cells_of_that_row(document_people):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s, name=s.people[1]['name']))
    assert result['rows'][1]['employee_id'] == s.people[0]['id']
    assert not result['rows'][1]['row_association_complete']
    assert result['rows'][1]['allowed_coordinates'] == []
    assert result['rows'][1]['cell_content_requirements'] == {}
    assert result['rows'][2]['row_association_complete']


@pytest.mark.asyncio
async def test_merged_layout_does_not_grant_cell_read_by_number_alone(document_people):
    s = document_people
    files = workbook(s)
    files['xl/worksheets/sheet1.xml'] = files['xl/worksheets/sheet1.xml'].replace('</worksheet>', '<mergeCells count="1"><mergeCell ref="A2:A3"/></mergeCells></worksheet>')
    result = await review(s, 'a.xlsx', pack(files))
    assert not result['rows'][1]['row_association_complete']
    assert result['rows'][1]['allowed_coordinates'] == []
    assert result['rows'][-1]['row_association_complete']


@pytest.mark.asyncio
async def test_unconfirmed_chinese_encoding_blocks_employee_cell_association(document_people):
    s = document_people
    content = csv_document(s).decode('utf-8-sig').encode('gb18030')
    result = await review(s, 'a.csv', content)
    assert not result['row_scope_complete'] and not result['original_scope_complete']
    assert all(not row['row_association_complete'] and row['allowed_coordinates'] == []
        for row in result['rows'] if row['kind'] == 'data')


@pytest.mark.asyncio
async def test_sensitive_bank_cell_has_own_permission_and_does_not_raise_other_cells_requirements(document_people):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s, extra_header='银行账号', extra_value='620000000000000001'))
    row = result['rows'][1]
    assert row['row_association_complete'] and row['row_complete']
    assert row['cell_content_requirements']['F2'] == [dict(code='employee:view_bank', context='approval')]
    assert row['cell_content_requirements']['D2'] == [dict(code='payroll:view_amount', context='payroll')]
    assert row['cell_content_requirements']['A2'] == []


@pytest.mark.asyncio
async def test_entire_original_and_individual_row_association_remain_separate(document_people):
    s = document_people
    files = workbook(s)
    files['docProps/custom.xml'] = '<Properties>不在工资行内的资料</Properties>'
    result = await review(s, 'a.xlsx', pack(files))
    assert result['row_scope_complete'] and not result['original_scope_complete']
    assert all(row['row_association_complete'] for row in result['rows'] if row['kind'] == 'data')
    assert not result['download_authorized']
