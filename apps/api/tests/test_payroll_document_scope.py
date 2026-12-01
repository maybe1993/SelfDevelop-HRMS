"""原件范围：真实员工数据库、全部原表、非单元格附件和只读保持。"""
import io
import json
from types import SimpleNamespace
from uuid import uuid4
from xml.sax.saxutils import escape
import zipfile

import pytest
import pytest_asyncio
from sqlalchemy import delete

from app.models.hr import LifecycleEvent, PersonnelProfile
from app.models.system import Employee
from app.services.payroll_document_scope import review_document_scope
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_annual_opening_native_sources import sources
from tests.test_payroll_document_reader import pack, xlsx_fixture


@pytest_asyncio.fixture
async def document_people(accounts):
    s = accounts
    admin, response = await s.login(is_admin=True)
    assert response.status_code == 200 and admin.cookies.get('session_id')
    people = []
    try:
        for index in range(2):
            number = '00' + str(int(uuid4().hex[:12], 16)) + str(index)
            name = f'原件范围合成员工{index}'
            result = await admin.post('/api/v1/hr/employees', json=dict(employee_no=number,
                name=name, hire_date='2026-01-01'))
            assert result.status_code == 201
            people.append(dict(id=result.json()['id'], employee_no=number, name=name))
        yield SimpleNamespace(factory=s.factory, people=people, accounts=s)
    finally:
        async with s.factory() as db:
            ids = [person['id'] for person in people]
            await db.execute(delete(PersonnelProfile).where(PersonnelProfile.employee_id.in_(ids)))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(ids)))
            await db.execute(delete(Employee).where(Employee.id.in_(ids)))
            await db.commit()


def csv_document(s, *, extra_header=None, extra_value=None, number=None, name=None):
    import csv
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(['工号', '姓名', '工资月份', '实发工资', '社保基数'] + ([extra_header] if extra_header else []))
    for index, person in enumerate(s.people):
        writer.writerow([number if index == 0 and number is not None else person['employee_no'],
            name if index == 0 and name is not None else person['name'], '2026-01', '-10.2500', '0'] + ([extra_value] if extra_header else []))
    return buffer.getvalue().encode('utf-8-sig')


def worksheet(headers, rows):
    body = []
    for number, values in enumerate([headers] + rows, 1):
        cells = []
        for index, value in enumerate(values):
            # 所有合成位置均A-Z，独立于被测服务的坐标转换。
            coordinate = chr(65 + index) + str(number)
            cells.append(f'<c r="{coordinate}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
        body.append(f'<row r="{number}">{"".join(cells)}</row>')
    return '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + ''.join(body) + '</sheetData></worksheet>'


def workbook(s):
    _, files = xlsx_fixture()
    files['xl/workbook.xml'] = files['xl/workbook.xml'].replace('name="原工资"', 'name="工资表"').replace('name="隐藏依据"', 'name="隐藏工资表"')
    for index, person in enumerate(s.people, 1):
        files[f'xl/worksheets/sheet{index}.xml'] = worksheet(['工号', '姓名', '实发工资'], [[person['employee_no'], person['name'], '10.2500']])
    return files


async def review(s, filename, content):
    async with s.factory() as db:
        result = await review_document_scope(db, filename=filename, content=content)
        assert not db.new and not db.dirty and not db.deleted
        assert not result['download_authorized']
        json.dumps(result, allow_nan=False)
        return result


@pytest.mark.asyncio
async def test_standard_csv_uses_real_employee_numbers_and_separate_sensitive_requirements_without_writes(document_people):
    s = document_people
    before = await sources(s.accounts)
    content = csv_document(s)
    result = await review(s, '原工资.csv', content)
    expected = sorted(person['id'] for person in s.people)
    assert result['row_scope_complete'] and result['original_scope_complete']
    assert result['row_employee_ids'] == result['original_employee_ids'] == expected
    assert result['original_content_requirements'] == [
        dict(code='insurance:view_base', context='insurance'), dict(code='payroll:view_amount', context='payroll')]
    assert result['status'] == 'CHECKED'
    assert [row['kind'] for row in result['rows']] == ['header', 'data', 'data']
    assert result['rows'][1]['employee_id'] == s.people[0]['id']
    assert result['rows'][1]['allowed_coordinates'] == ['A2', 'B2', 'C2', 'D2', 'E2']
    assert all(row['row_complete'] for row in result['rows'])
    assert await review(s, '原工资.csv', content) == result
    assert await sources(s.accounts) == before


@pytest.mark.asyncio
async def test_pure_xlsx_all_hidden_sheets_are_in_complete_employee_set(document_people):
    s = document_people
    result = await review(s, 'a.xlsx', pack(workbook(s)))
    assert result['row_scope_complete'] and result['original_scope_complete']
    assert result['row_employee_ids'] == result['original_employee_ids'] == sorted(person['id'] for person in s.people)
    assert {row['sheet_index'] for row in result['rows']} == {0, 1}
    assert result['rows'][-1]['employee_id'] == s.people[1]['id']
    assert result['original_issues'] == []


@pytest.mark.asyncio
async def test_xlsx_shared_strings_must_all_belong_to_used_standard_cells(document_people):
    s = document_people
    files = workbook(s)
    files['xl/worksheets/sheet1.xml'] = files['xl/worksheets/sheet1.xml'].replace(
        '<c r="C1" t="inlineStr"><is><t>实发工资</t></is></c>', '<c r="C1" t="s"><v>0</v></c>')
    files['xl/sharedStrings.xml'] = '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1"><si><t>实发工资</t></si></sst>'
    files['[Content_Types].xml'] = files['[Content_Types].xml'].replace('</Types>', '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>')
    files['xl/_rels/workbook.xml.rels'] = files['xl/_rels/workbook.xml.rels'].replace('</Relationships>', '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>')
    result = await review(s, 'a.xlsx', pack(files))
    assert result['row_scope_complete'] and result['original_scope_complete']
    assert result['original_issues'] == []


@pytest.mark.asyncio
@pytest.mark.parametrize('number', ['unknown-employee', ' 0007', '0007 '])
async def test_unknown_or_trimmed_number_never_guesses_employee_from_real_name(document_people, number):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s, number=number))
    assert not result['row_scope_complete'] and not result['original_scope_complete']
    assert result['rows'][1]['employee_id'] is None
    assert result['row_employee_ids'] == [s.people[1]['id']]
    assert result['original_employee_ids'] == []
    assert any(issue['code'] == 'EMPLOYEE_UNRESOLVED' for issue in result['issues'])


@pytest.mark.asyncio
async def test_name_mismatch_and_removed_leading_zero_are_not_accepted(document_people):
    s = document_people
    for content in (csv_document(s, number=s.people[0]['employee_no'].lstrip('0')), csv_document(s, name=s.people[1]['name'])):
        result = await review(s, 'a.csv', content)
        assert not result['row_scope_complete'] and not result['original_scope_complete']
        assert not result['rows'][1]['row_complete']


@pytest.mark.asyncio
@pytest.mark.parametrize('header,value', [('补充内容', '另一个人的资料'), ('备注', '另一个人的资料'),
    ('实发工资说明', '123'), ('银行账号', '620000000000000001')])
async def test_unknown_and_free_text_columns_block_complete_scope_but_known_bank_is_classified(document_people, header, value):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s, extra_header=header, extra_value=value))
    if header == '银行账号':
        assert result['row_scope_complete'] and result['original_scope_complete']
        assert dict(code='employee:view_bank', context='approval') in result['original_content_requirements']
    else:
        assert not result['row_scope_complete'] and not result['original_scope_complete']
        assert 'F2' not in result['rows'][1]['allowed_coordinates']
        assert set(result['identified_employee_ids']) == {person['id'] for person in s.people}


@pytest.mark.asyncio
@pytest.mark.parametrize('header,value,code,context', [
    ('身份证号', '11010119900101001X', 'employee:view_identity', 'personnel'),
    ('联系电话', '+8613800000000', 'employee:view_contact', 'personnel'),
    ('入职日期', '2026-01-01', 'employee:view_dates', 'personnel'),
])
async def test_known_sensitive_columns_keep_their_existing_field_contexts(document_people, header, value, code, context):
    result = await review(document_people, 'a.csv', csv_document(document_people, extra_header=header, extra_value=value))
    assert result['row_scope_complete'] and result['original_scope_complete']
    requirement = dict(code=code, context=context)
    assert requirement in result['original_content_requirements']
    assert requirement in result['rows'][1]['content_requirements']


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['formula', 'unknown_hidden_table', 'numeric_employee_number', 'unknown_hidden_column'])
async def test_formula_unknown_hidden_data_and_number_format_never_define_complete_row_scope(document_people, change):
    s = document_people
    files = workbook(s)
    path = 'xl/worksheets/sheet2.xml'
    if change == 'formula':
        files[path] = files[path].replace('<c r="C2" t="inlineStr"><is><t>10.2500</t></is></c>', '<c r="C2"><f>1+1</f><v>2</v></c>')
    elif change == 'unknown_hidden_table':
        files[path] = worksheet(['说明'], [['另一人资料']])
    elif change == 'numeric_employee_number':
        files[path] = files[path].replace(f'<c r="A2" t="inlineStr"><is><t>{s.people[1]["employee_no"]}</t></is></c>', '<c r="A2" s="0"><v>7</v></c>')
    else:
        files[path] = worksheet(['工号', '其他内容'], [[s.people[1]['employee_no'], '另一人资料']]).replace('<sheetData>', '<cols><col min="2" max="2" hidden="1"/></cols><sheetData>')
    result = await review(s, 'a.xlsx', pack(files))
    assert not result['row_scope_complete'] and not result['original_scope_complete']
    assert result['original_employee_ids'] == []


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['comment_part', 'image_part', 'embedded_object', 'properties', 'header_footer',
    'defined_name', 'unused_shared_string', 'unlisted_sheet', 'xml_comment', 'xml_instruction', 'zip_comment', 'trailing_bytes', 'custom_style_text', 'unreviewed_sheet_name'])
async def test_noncell_payload_blocks_original_download_without_disabling_known_controlled_rows(document_people, change):
    s = document_people
    files = workbook(s)
    if change == 'comment_part':
        files['xl/comments/comment1.xml'] = '<comments>另一人资料</comments>'
    elif change == 'image_part':
        files['xl/media/image1.png'] = b'not-a-visible-cell'
    elif change == 'embedded_object':
        files['xl/embeddings/oleObject1.bin'] = b'another-person'
    elif change == 'properties':
        files['docProps/custom.xml'] = '<Properties>另一人资料</Properties>'
    elif change == 'header_footer':
        files['xl/worksheets/sheet1.xml'] = files['xl/worksheets/sheet1.xml'].replace('</worksheet>', '<headerFooter><oddHeader>另一人资料</oddHeader></headerFooter></worksheet>')
    elif change == 'defined_name':
        files['xl/workbook.xml'] = files['xl/workbook.xml'].replace('</workbook>', '<definedNames><definedName name="其他人员">"另一人资料"</definedName></definedNames></workbook>')
    elif change == 'unused_shared_string':
        files['xl/sharedStrings.xml'] = '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>另一人资料</t></si></sst>'
    elif change == 'unlisted_sheet':
        files['xl/worksheets/sheet3.xml'] = worksheet(['其他人员'], [['另一人资料']])
    elif change == 'xml_comment':
        files['xl/workbook.xml'] = files['xl/workbook.xml'].replace('</workbook>', '<!--另一人资料--></workbook>')
    elif change == 'xml_instruction':
        files['xl/workbook.xml'] = '<?xml-stylesheet href="other-person"?>' + files['xl/workbook.xml']
    elif change == 'custom_style_text':
        files['xl/styles.xml'] = files['xl/styles.xml'].replace('name="Normal"', 'name="另一人资料"')
    elif change == 'unreviewed_sheet_name':
        files['xl/workbook.xml'] = files['xl/workbook.xml'].replace('name="工资表"', 'name="另一人资料"')
    content = pack(files)
    if change == 'zip_comment':
        target = io.BytesIO(content)
        with zipfile.ZipFile(target, 'a') as archive:
            archive.comment = '另一人资料'.encode()
        content = target.getvalue()
    elif change == 'trailing_bytes':
        content += b'another-person'
    result = await review(s, 'a.xlsx', content)
    assert result['row_scope_complete']
    assert result['row_employee_ids'] == sorted(person['id'] for person in s.people)
    assert not result['original_scope_complete'] and result['original_employee_ids'] == []
    assert result['original_content_requirements'] == []
    assert result['original_issues']
    assert result['status'] == 'NEEDS_REVIEW'
    assert all(row['row_complete'] for row in result['rows'])


@pytest.mark.asyncio
async def test_xls_standard_rows_do_not_prove_hidden_noncell_biff_content_is_safe(document_people):
    import xlwt
    s = document_people
    book = xlwt.Workbook()
    sheet = book.add_sheet('工资表')
    for column, header in enumerate(['工号', '姓名', '实发工资']):
        sheet.write(0, column, header)
    for row, person in enumerate(s.people, 1):
        for column, value in enumerate([person['employee_no'], person['name'], 10.25]):
            sheet.write(row, column, value)
    target = io.BytesIO(); book.save(target)
    result = await review(s, 'a.xls', target.getvalue())
    assert result['row_scope_complete']
    assert not result['original_scope_complete']
    assert result['original_issues'][0]['code'] == 'XLS_NONCELL_CONTENT_UNREVIEWED'


@pytest.mark.asyncio
async def test_employee_reference_is_reread_and_all_original_payroll_fields_are_preserved(document_people):
    s = document_people
    before = await sources(s.accounts)
    content = csv_document(s)
    first = await review(s, 'a.csv', content)
    async with s.factory() as db:
        employee = await db.get(Employee, s.people[0]['id'])
        original = employee.name
        employee.name = '已更新的合成员工姓名'
        await db.commit()
    second = await review(s, 'a.csv', content)
    assert not second['row_scope_complete'] and not second['original_scope_complete']
    assert first['employee_reference_digest'] != second['employee_reference_digest']
    assert first['content_sha256'] == second['content_sha256']
    async with s.factory() as db:
        employee = await db.get(Employee, s.people[0]['id'])
        employee.name = original
        await db.commit()
    assert await sources(s.accounts) == before


@pytest.mark.asyncio
async def test_scope_never_returns_raw_names_amounts_or_unknown_text(document_people):
    s = document_people
    result = await review(s, 'a.csv', csv_document(s, extra_header='未知内容', extra_value='禁止返回的原文字'))
    text = json.dumps(result, ensure_ascii=False)
    assert all(person['name'] not in text and person['employee_no'] not in text for person in s.people)
    assert '禁止返回的原文字' not in text and '-10.2500' not in text
    assert 'allowed_coordinates' in text and 'EMPLOYEE_UNRESOLVED' not in text
