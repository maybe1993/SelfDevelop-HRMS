"""纯文件读取回归；全部为合成资料，只能由主任务在服务器运行。"""
import hashlib
import io
import json
import struct
import zipfile
from datetime import datetime

import pytest

from app.services.payroll_document_reader import inspect_document, read_document_rows


def xlsx_fixture():
    # 独立构造OOXML原文件：故意留下虚大的dimension、样式空格和空行。
    files = {
        '[Content_Types].xml': '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Default Extension="xml" ContentType="application/xml"/>
          <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
          <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
          <Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
          <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>''',
        '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': '''<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
          <sheets><sheet name="原工资" sheetId="1" r:id="rId1"/><sheet name="隐藏依据" sheetId="2" state="veryHidden" r:id="rId2"/></sheets></workbook>''',
        'xl/_rels/workbook.xml.rels': '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
          <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
          <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
          <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>''',
        'xl/styles.xml': '''<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
          <fonts count="1"><font><name val="Arial"/><sz val="10"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
          <borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14" applyNumberFormat="1"/></cellXfs>
          <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>''',
        'xl/worksheets/sheet1.xml': '''<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><dimension ref="A1:XFD1048576"/>
          <cols><col min="4" max="4" hidden="1" width="12"/></cols><sheetData>
          <row r="2"><c r="B2" t="inlineStr"><is><t>001234567890123456789</t></is></c><c r="C2"><v>0</v></c><c r="D2"><v>1234567890.1234</v></c></row>
          <row r="4" hidden="1"><c r="B4" s="1"><v>45292</v></c><c r="C4" t="b"><v>0</v></c><c r="D4"><f>SUM(C2:D2)</f><v>1234567890.1234</v></c><c r="E4" t="e"><v>#DIV/0!</v></c></row>
          <row r="6"><c r="B6" t="inlineStr"><is><t>备注</t></is></c></row><row r="999"><c r="Z999" s="0"/></row></sheetData>
          <mergeCells count="1"><mergeCell ref="B6:C6"/></mergeCells></worksheet>''',
        'xl/worksheets/sheet2.xml': '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="7"><c r="C7" t="inlineStr"><is><t>原依据</t></is></c></row></sheetData></worksheet>',
    }
    return pack(files), files


def pack(files):
    target = io.BytesIO()
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return target.getvalue()


def xls_fixture():
    # xlwt只用于服务器生成可信合成原件，不是应用读取/执行用户文件的依赖。
    import xlwt
    book = xlwt.Workbook()
    sheet = book.add_sheet('原工资')
    sheet.write(1, 1, '0007')
    sheet.write(1, 2, 0)
    sheet.write(3, 1, datetime(2024, 1, 1), xlwt.easyxf(num_format_str='YYYY-MM-DD'))
    sheet.write(3, 2, False)
    sheet.write(3, 3, xlwt.Formula('C2+1'))
    sheet.row(3).hidden = True
    sheet.col(3).hidden = True
    hidden = book.add_sheet('隐藏依据')
    hidden.visibility = 1
    hidden.write(6, 2, '原依据')
    empty = book.add_sheet('空表')
    empty.write(99, 25, '', xlwt.easyxf('font: bold on'))
    target = io.BytesIO()
    book.save(target)
    return target.getvalue()


def test_xlsx_real_content_bounds_hidden_sheets_and_unchanged_bytes():
    content, _ = xlsx_fixture()
    original = bytes(content)
    value = inspect_document('原工资.XLSX', content)
    assert value['format'] == 'xlsx'
    assert value['content_sha256'] == hashlib.sha256(original).hexdigest()
    assert content == original
    assert value['byte_count'] == len(original)
    assert value['sheets'][0]['data_range'] == dict(first_row=2, last_row=6, first_column=2, last_column=5, address='B2:E6')
    assert value['sheets'][0]['nonempty_cell_count'] == 8
    assert value['sheets'][0]['nonempty_row_count'] == 3
    assert value['sheets'][0]['merged_ranges'] == ['B6:C6']
    assert value['sheets'][1]['name'] == '隐藏依据'
    assert value['sheets'][1]['visibility'] == 'veryHidden'
    assert value['sheets'][1]['data_range']['address'] == 'C7:C7'
    assert value['employee_scope'] is None and value['scope_complete'] is False
    assert value['review_status'] == 'NEEDS_REVIEW'
    assert all('cells' not in sheet for sheet in value['sheets'])
    assert {n['code'] for n in value['notices']} >= {'HIDDEN_SHEETS', 'FORMULAS_UNVERIFIED', 'LAYOUT_UNCONFIRMED'}
    json.dumps(value, allow_nan=False)


def test_xlsx_rows_keep_zero_identifiers_exact_numbers_dates_and_formula_cache_separate():
    content, _ = xlsx_fixture()
    value = read_document_rows('原工资.xlsx', content, sheet_index=0, start_row=2, end_row=4)
    by = {cell['coordinate']: cell for row in value['rows'] for cell in row['cells']}
    assert by['B2']['value'] == '001234567890123456789' and by['B2']['kind'] == 'text'
    assert by['C2']['value'] == '0' and by['C2']['kind'] == 'number'
    assert by['D2']['value'] == '1234567890.1234'
    assert by['B4']['value'] == '2024-01-01T00:00:00' and by['B4']['kind'] == 'datetime'
    assert by['C4']['value'] is False
    assert by['D4']['kind'] == 'formula' and by['D4']['value'] is None
    assert by['D4']['formula'] == 'SUM(C2:D2)'
    assert by['D4']['cached_value'] == '1234567890.1234' and by['D4']['formula_evaluated'] is False
    assert by['D4']['row_hidden'] and by['D4']['column_hidden']
    assert by['E4']['kind'] == 'error' and by['E4']['value'] == '#DIV/0!'
    assert value['rows'][1] == {'row': 3, 'cells': []}
    assert all(cell['verified'] is False for cell in by.values())
    json.dumps(value, allow_nan=False)


def test_xlsx_no_formula_cache_is_still_nonempty_unverified_formula():
    _, files = xlsx_fixture()
    files['xl/worksheets/sheet1.xml'] = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="5"><c r="G5"><f>1+1</f><v/></c></row></sheetData></worksheet>'
    content = pack(files)
    value = inspect_document('a.xlsx', content)
    assert value['sheets'][0]['data_range']['address'] == 'G5:G5'
    assert value['sheets'][0]['formula_count'] == 1
    cell = read_document_rows('a.xlsx', content, sheet_index=0, start_row=5, end_row=5)['rows'][0]['cells'][0]
    assert cell['cached_value'] is None and cell['verified'] is False


def test_xls_real_ole_bounds_hidden_types_and_formula_even_with_empty_cache():
    content = xls_fixture()
    before = hashlib.sha256(content).hexdigest()
    value = inspect_document('a.xls', content)
    assert value['format'] == 'xls' and value['biff_version'] == 80
    assert value['sheets'][0]['data_range']['address'] == 'B2:D4'
    assert value['sheets'][0]['formula_count'] == 1
    assert value['sheets'][1]['name'] == '隐藏依据' and value['sheets'][1]['visibility'] == 'hidden'
    assert value['sheets'][1]['data_range']['address'] == 'C7:C7'
    assert value['sheets'][2]['data_range'] is None
    rows = read_document_rows('a.xls', content, sheet_index=0, start_row=2, end_row=4)['rows']
    by = {cell['coordinate']: cell for row in rows for cell in row['cells']}
    assert by['B2']['value'] == '0007' and by['C2']['value'] == '0.0'
    assert by['B4']['value'] == '2024-01-01T00:00:00'
    assert by['C4']['value'] is False
    assert by['D4']['kind'] == 'formula' and by['D4']['value'] is None
    assert by['D4']['formula'] is None and by['D4']['formula_evaluated'] is False
    assert len(by['D4']['formula_record_digest']) == 64
    assert by['D4']['row_hidden'] and by['D4']['column_hidden']
    assert all(cell['verified'] is False for cell in by.values())
    assert hashlib.sha256(content).hexdigest() == before
    json.dumps(value, allow_nan=False)


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-8-sig', 'gb18030', 'big5', 'utf-16'])
def test_csv_chinese_encodings_bom_exact_text_and_original_physical_lines(encoding):
    text = 'ID,amount,note\r\n0007,100.2300,"首行\r\n次行"\r\n\r\n0008,0,末行\r\n'
    content = text.encode(encoding)
    summary = inspect_document('工资.csv', content)
    assert summary['format'] == 'csv'
    assert summary['sheets'][0]['data_range']['address'] == 'A1:C4'
    assert summary['physical_line_count'] == 5
    rows = read_document_rows('工资.csv', content, sheet_index=0, start_row=2, end_row=4,
        encoding=encoding if encoding in ('gb18030', 'big5', 'utf-16') else 'utf-8-sig')['rows']
    assert [cell['value'] for cell in rows[0]['cells']] == ['0007', '100.2300', '首行\r\n次行']
    assert (rows[0]['line_start'], rows[0]['line_end']) == (2, 3)
    assert rows[1]['cells'] == [] and rows[1]['line_start'] == 4
    assert rows[2]['cells'][1]['value'] == '0'
    assert all(cell['kind'] == 'text' and cell['verified'] is False for cell in rows[0]['cells'])
    assert summary['scope_complete'] is False
    assert summary['content_sha256'] == hashlib.sha256(content).hexdigest()


@pytest.mark.parametrize('separator', [',', ';', '\t'])
def test_csv_delimiters_and_formula_like_text_are_never_executed(separator):
    content = (f'编号{separator}工资\n0007{separator}=1+1\n0008{separator}0\n').encode()
    summary = inspect_document('a.csv', content)
    assert summary['delimiter'] == separator
    cell = read_document_rows('a.csv', content, sheet_index=0, start_row=2, end_row=2)['rows'][0]['cells'][1]
    assert cell['value'] == '=1+1' and cell['kind'] == 'formula_text'
    assert cell['verified'] is False
    assert summary['sheets'][0]['formula_count'] == 1


def test_csv_single_column_layout_empty_rows_and_whitespace_are_preserved():
    content = b'001\n\n \n0\n'
    summary = inspect_document('a.csv', content)
    assert summary['sheets'][0]['data_range']['address'] == 'A1:A4'
    assert summary['sheets'][0]['nonempty_row_count'] == 3
    assert read_document_rows('a.csv', content, sheet_index=0, start_row=2, end_row=3)['rows'] == [
        dict(row=2, cells=[], line_start=2, line_end=2),
        dict(row=3, cells=[dict(row=3, column=1, coordinate='A3', kind='text', value=' ', verified=False)], line_start=3, line_end=3)]


@pytest.mark.parametrize('filename,content', [
    ('a.xls', b'not excel'), ('a.xlsx', b'not excel'), ('a.csv', b'\x00\x01\x02'),
    ('a.csv', b'<html><table><tr><td>0</td></tr></table></html>'),
    ('a.xlsm', b'not excel'), ('a.xlsx', b'PKnot-a-zip'), ('a.csv', b'a,"unfinished'),
    ('a.csv', b''), ('a.csv', bytearray(b'a')), ('a\x00.csv', b'a'),
])
def test_wrong_format_corruption_and_nonbytes_are_chinese_value_errors(filename, content):
    with pytest.raises(ValueError) as error:
        inspect_document(filename, content)
    assert any('\u4e00' <= char <= '\u9fff' for char in str(error.value))


def test_xlsx_and_xls_must_not_be_accepted_as_renamed_csv():
    for content in (xlsx_fixture()[0], xls_fixture()):
        with pytest.raises(ValueError):
            inspect_document('a.csv', content)


@pytest.mark.parametrize('change', ['macro', 'external_sheet', 'large_merge', 'xml_entity', 'duplicate_cell', 'duplicate_sheet'])
def test_xlsx_incomplete_or_unsafe_structure_does_not_return_partial_success(change):
    _, files = xlsx_fixture()
    if change == 'macro':
        files['xl/vbaProject.bin'] = b'not-executed'
    elif change == 'external_sheet':
        files['xl/_rels/workbook.xml.rels'] = files['xl/_rels/workbook.xml.rels'].replace('Target="worksheets/sheet1.xml"', 'TargetMode="External" Target="https://example.invalid/never-read"')
    elif change == 'large_merge':
        files['xl/worksheets/sheet1.xml'] = files['xl/worksheets/sheet1.xml'].replace('B6:C6', 'A1:XFD1048576')
    elif change == 'xml_entity':
        files['xl/workbook.xml'] = '<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///never-read">]>' + files['xl/workbook.xml'].replace('原工资', '&secret;')
    elif change == 'duplicate_cell':
        files['xl/worksheets/sheet1.xml'] = files['xl/worksheets/sheet1.xml'].replace('<c r="C2">', '<c r="B2">')
    else:
        files['xl/workbook.xml'] = files['xl/workbook.xml'].replace('name="隐藏依据"', 'name="原工资"')
    with pytest.raises(ValueError):
        inspect_document('a.xlsx', pack(files))


@pytest.mark.parametrize('parameters', [dict(sheet_index=-1, start_row=1, end_row=1),
    dict(sheet_index=1, start_row=1, end_row=1), dict(sheet_index=0, start_row=0, end_row=1),
    dict(sheet_index=0, start_row=1, end_row=501), dict(sheet_index=True, start_row=1, end_row=1)])
def test_row_locator_rejects_wrong_sheet_invalid_rows_and_oversized_pages(parameters):
    with pytest.raises(ValueError):
        read_document_rows('a.csv', b'a,b', **parameters)


def test_reading_does_not_write_files_and_does_not_log_values(monkeypatch, capsys, caplog):
    content = xls_fixture()
    def forbidden(*args, **kwargs):
        raise AssertionError('读取层不应访问文件路径')
    monkeypatch.setattr('builtins.open', forbidden)
    assert inspect_document('/never/public/payroll.xls', content)['format'] == 'xls'
    captured = capsys.readouterr()
    assert captured.out == '' and captured.err == '' and not caplog.records


def test_biff_truncated_formula_is_not_silently_treated_as_verified_number():
    from app.services.payroll_document_reader import _biff_sheets
    bof = struct.pack('<HHHH', 0x0809, 4, 0x0600, 0x0005)
    # 指向工作表的真实偏移，但FORMULA声明长度超出文件；应整体拒绝。
    bound = struct.pack('<HHIBBBB', 0x0085, 9, 25, 0, 0, 1, 0) + b'A'
    eof = struct.pack('<HH', 0x000A, 0)
    sheet_bof = struct.pack('<HHHH', 0x0809, 4, 0x0600, 0x0010)
    with pytest.raises(ValueError):
        _biff_sheets(bof + bound + eof + sheet_bof + struct.pack('<HH', 6, 30) + b'x')
