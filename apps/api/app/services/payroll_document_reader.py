"""只读工资附件；不识别员工、不确认金额、不保存或执行文件内容。"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import csv
import hashlib
import io
import math
from pathlib import PurePosixPath
import posixpath
import struct
import zipfile


POLICY = 'payroll-document-read-v1'
MAX_EXPANDED_BYTES = 96 * 1024 * 1024
MAX_CELL_RECORDS = 100_000
MAX_SHEETS = 256
OLE_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}


class DocumentReadError(ValueError):
    pass


def _fail(message='文件内容与格式不符，或文件已损坏，请提供原始Excel或CSV文件'):
    raise DocumentReadError(message)


def _column(number):
    result = ''
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _position(coordinate):
    # 不靠工作表声明的最大行列推断实际内容，也不接受重名/错位单元格。
    import re
    match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', coordinate or '')
    if not match:
        _fail()
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - 64
    row = int(match[2])
    if row > 1_048_576 or column > 16_384:
        _fail()
    return row, column


def _cell(row, column, kind, value, **extra):
    return dict(row=row, column=column, coordinate=f'{_column(column)}{row}',
        kind=kind, value=value, verified=False, **extra)


def _value(value):
    if isinstance(value, bool):
        return 'boolean', value
    if isinstance(value, (datetime, date, time)):
        return 'datetime' if isinstance(value, datetime) else ('date' if isinstance(value, date) else 'time'), value.isoformat()
    if isinstance(value, timedelta):
        return 'duration', str(Decimal(str(value.total_seconds())))
    if isinstance(value, (int, float, Decimal)):
        if not math.isfinite(value):
            _fail('文件中有无法读取的数字，请检查原文件')
        return 'number', str(value)
    if isinstance(value, str):
        return 'text', value
    _fail()


def _sheet(index, name, state, cells, **extra):
    if len(cells) > MAX_CELL_RECORDS:
        _fail('文件单元格过多，请拆分文件后再读取；本次没有读取部分结果')
    if cells:
        top, bottom = min(c['row'] for c in cells), max(c['row'] for c in cells)
        left, right = min(c['column'] for c in cells), max(c['column'] for c in cells)
        bounds = dict(first_row=top, last_row=bottom, first_column=left, last_column=right,
            address=f'{_column(left)}{top}:{_column(right)}{bottom}')
    else:
        bounds = None
    return dict(index=index, name=name, visibility=state, kind='worksheet',
        data_range=bounds, nonempty_cell_count=len(cells),
        nonempty_row_count=len({c['row'] for c in cells}),
        formula_count=sum(c['kind'] in ('formula', 'formula_text') for c in cells),
        read_status='READABLE', review_status='NEEDS_REVIEW', layout_status='UNMAPPED',
        cells=sorted(cells, key=lambda c: (c['row'], c['column'])), **extra)


def _xlsx(content):
    # 明确导入安全XML解析器；不依赖镜像内某个可选库是否碰巧已安装。
    from defusedxml.ElementTree import fromstring
    from openpyxl import load_workbook

    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if (len(names) != len(set(names)) or len(names) > 5000
                or sum(info.file_size for info in infos) > MAX_EXPANDED_BYTES
                or any(info.flag_bits & 1 for info in infos)
                or any(name.startswith('/') or '..' in PurePosixPath(name).parts for name in names)):
            _fail('Excel压缩内容无法安全读取，请检查原文件或拆分后重试')
        if '[Content_Types].xml' not in names or 'xl/workbook.xml' not in names:
            _fail()
        types = archive.read('[Content_Types].xml')
        fromstring(types)
        if b'macroEnabled' in types or any(name.lower().endswith('vbaproject.bin') for name in names):
            _fail('请提供普通.xlsx文件；本次不读取带宏的Excel文件，原文件保留')
        workbook_xml = fromstring(archive.read('xl/workbook.xml'))
        relationships = fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        rels = {row.attrib['Id']: row.attrib for row in relationships}
        sheets = []
        sheet_names = set()
        record_count = 0
        for node in workbook_xml.findall('s:sheets/s:sheet', NS):
            if node.attrib['name'] in sheet_names:
                _fail('Excel有重名工作表，无法准确定位原数据，请检查原文件')
            sheet_names.add(node.attrib['name'])
            relation = rels[node.attrib[f'{{{NS["r"]}}}id']]
            if relation.get('TargetMode') == 'External':
                _fail('工作表指向外部文件，请提供包含完整原数据的Excel文件')
            target = relation['Target']
            target = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl', target))
            if not target.startswith('xl/') or target not in names:
                _fail()
            kind = relation.get('Type', '').rsplit('/', 1)[-1]
            elements = fromstring(archive.read(target))
            records = elements.findall('s:sheetData/s:row/s:c', NS) if kind == 'worksheet' else []
            record_count += len(records)
            for merge in elements.findall('s:mergeCells/s:mergeCell', NS):
                first, last = merge.attrib['ref'].split(':')
                top, left = _position(first)
                bottom, right = _position(last)
                if bottom < top or right < left:
                    _fail()
                record_count += (bottom - top + 1) * (right - left + 1)
            if record_count > MAX_CELL_RECORDS or len(sheets) >= MAX_SHEETS:
                _fail('Excel内容过多，请拆分文件后再读取；本次没有读取部分结果')
            sheets.append((node, kind, records, elements))
        if not sheets:
            _fail('Excel中没有可以读取的工作表，请检查原文件')
        # 不打开外链，不保留VBA，不重算；仅按XML实际存在的位置读取类型。
        book = load_workbook(io.BytesIO(content), read_only=False, data_only=False, keep_links=False, keep_vba=False)
        try:
            result = []
            for index, (node, kind, records, elements) in enumerate(sheets):
                name, state = node.attrib['name'], node.attrib.get('state', 'visible')
                if kind != 'worksheet':
                    summary = _sheet(index, name, state, [])
                    summary.update(kind=kind, read_status='UNSUPPORTED_SHEET', review_status='NEEDS_REVIEW')
                    result.append(summary)
                    continue
                worksheet = book[name]
                seen, cells = set(), []
                for record in records:
                    coordinate = record.attrib.get('r')
                    row, column = _position(coordinate)
                    if coordinate in seen:
                        _fail('Excel同一位置有重复内容，请检查原文件')
                    seen.add(coordinate)
                    actual, formula = worksheet[coordinate], record.find('s:f', NS)
                    raw_value = record.find('s:v', NS)
                    raw_value = None if raw_value is None else raw_value.text
                    extra = dict(number_format=actual.number_format, row_hidden=bool(worksheet.row_dimensions[row].hidden),
                        column_hidden=any(dimension.hidden and dimension.min <= column <= dimension.max
                            for dimension in worksheet.column_dimensions.values()))
                    if formula is not None:
                        cells.append(_cell(row, column, 'formula', None, formula=formula.text,
                            formula_attributes=dict(formula.attrib), cached_value=raw_value,
                            cached_type=record.attrib.get('t', 'n'), formula_evaluated=False, **extra))
                    elif actual.value is not None and actual.value != '':
                        kind_value, value = _value(actual.value)
                        if kind_value == 'number' and raw_value is not None:
                            value = raw_value  # 保留原十进制内容，不能经float变动金额。
                        if actual.data_type == 'e':
                            kind_value = 'error'
                        cells.append(_cell(row, column, kind_value, value, raw_value=raw_value, **extra))
                merged = [record.attrib['ref'] for record in elements.findall('s:mergeCells/s:mergeCell', NS)]
                result.append(_sheet(index, name, state, cells, merged_ranges=merged))
            return result, dict(has_external_links=any(name.startswith('xl/externalLinks/') for name in names))
        finally:
            book.close()


def _biff_sheets(stream):
    """只定位BIFF5/8的工作表和公式记录；不解析/执行公式token或宏。"""
    position, bounds, records = 0, [], 0
    version = None
    while position + 4 <= len(stream):
        code, length = struct.unpack_from('<HH', stream, position)
        end = position + 4 + length
        if end > len(stream):
            _fail()
        payload = stream[position + 4:end]
        if position == 0 and (code != 0x0809 or len(payload) < 4 or struct.unpack_from('<H', payload)[0] not in (0x0500, 0x0600)):
            _fail('这份.xls的版本暂不能完整读取，请用Excel另存为普通.xlsx，原文件保留')
        if position == 0:
            version = struct.unpack_from('<H', payload)[0]
        if code == 0x0085:
            if length < 8:
                _fail()
            offset, state, kind = struct.unpack_from('<IBB', payload)
            count = payload[6]
            if version == 0x0600:
                width = 2 if payload[7] & 1 else 1
                if 8 + count * width > length:
                    _fail()
                name = payload[8:8 + count * width].decode('utf-16-le' if width == 2 else 'latin1')
                raw_name = None
            else:
                if 7 + count > length:
                    _fail()
                name, raw_name = None, payload[7:7 + count]
            bounds.append(dict(offset=offset, state=state, kind=kind, name=name, raw_name=raw_name))
            if len(bounds) > MAX_SHEETS:
                _fail('Excel工作表过多，请拆分文件后再读取')
        if code == 0x002F:
            _fail('文件有密码保护，请提供可直接打开的原工资文件')
        position = end
        if code == 0x000A:
            break
    if not bounds or len(bounds) > MAX_SHEETS:
        _fail()
    starts = sorted(item['offset'] for item in bounds)
    if len(starts) != len(set(starts)):
        _fail()
    for item in bounds:
        position, formulas, finished, depth = item['offset'], {}, False, 0
        stop = next((offset for offset in starts if offset > position), len(stream))
        if position + 4 > len(stream) or struct.unpack_from('<H', stream, position)[0] != 0x0809:
            _fail()
        while position + 4 <= stop:
            code, length = struct.unpack_from('<HH', stream, position)
            records += 1
            if records > MAX_CELL_RECORDS:
                _fail('Excel记录过多，请拆分文件后再读取；本次没有读取部分结果')
            end = position + 4 + length
            if end > stop:
                _fail()
            if code == 0x0006 and depth == 1:
                if length < 20:
                    _fail()
                row, column = struct.unpack_from('<HH', stream, position + 4)
                coordinate = row + 1, column + 1
                if coordinate in formulas:
                    _fail()
                formulas[coordinate] = hashlib.sha256(stream[position:end]).hexdigest()
            position = end
            if code == 0x0809:
                depth += 1
            if code == 0x000A:
                depth -= 1
                if depth == 0:
                    finished = True
                    break
        if not finished:
            _fail()
        item['formulas'] = formulas
    return bounds


def _xls(content):
    import olefile
    import xlrd

    with olefile.OleFileIO(io.BytesIO(content), raise_defects=olefile.DEFECT_INCORRECT) as container:
        paths = container.listdir()
        candidates = [name for name in ('Workbook', 'Book') if container.exists(name)]
        if len(candidates) != 1:
            _fail()
        if container.get_size(candidates[0]) > MAX_EXPANDED_BYTES:
            _fail('Excel内容过多，请拆分文件后再读取')
        stream = container.openstream(candidates[0]).read()
        bounds = _biff_sheets(stream)
        has_macros = any(any('vba' in part.lower() for part in path) for path in paths) or any(b['kind'] in (1, 6) for b in bounds)
    # xlrd默认可能把原单元格写入诊断输出；指定内存输出且绝不转发异常原文。
    book = xlrd.open_workbook(file_contents=content, logfile=io.StringIO(), formatting_info=True,
        on_demand=True, ragged_rows=True, ignore_workbook_corruption=False)
    try:
        if book.biff_version not in (50, 70, 80):
            _fail('这份.xls的版本暂不能完整读取，请用Excel另存为普通.xlsx，原文件保留')
        if book.nsheets != sum(bound['kind'] == 0 for bound in bounds):
            _fail('Excel工作表清单无法完整对应，请检查原文件')
        worksheets = iter(book.sheets())
        result, record_count = [], 0
        for index, bound in enumerate(bounds):
            state = {0: 'visible', 1: 'hidden', 2: 'veryHidden'}.get(bound['state'])
            if state is None:
                _fail()
            if bound['kind'] != 0:
                name = bound['name'] if bound['name'] is not None else bound['raw_name'].decode(book.encoding)
                summary = _sheet(index, name, state, [])
                summary.update(kind={1: 'macro', 2: 'chart', 6: 'vb_module'}.get(bound['kind'], 'unknown'),
                    read_status='UNSUPPORTED_SHEET')
                result.append(summary)
                continue
            worksheet = next(worksheets)
            expected_name = bound['name'] if bound['name'] is not None else bound['raw_name'].decode(book.encoding)
            if worksheet.name != expected_name:
                _fail('Excel工作表名称与原位置对不上，请检查原文件')
            cells, observed = [], set()
            for row in range(worksheet.nrows):
                record_count += worksheet.row_len(row)
                if record_count > MAX_CELL_RECORDS:
                    _fail('Excel单元格过多，请拆分文件后再读取；本次没有读取部分结果')
                for column in range(worksheet.row_len(row)):
                    actual = worksheet.cell(row, column)
                    coordinate = row + 1, column + 1
                    is_formula = coordinate in bound['formulas']
                    if actual.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) and not is_formula:
                        continue
                    if actual.ctype == xlrd.XL_CELL_TEXT and actual.value == '' and not is_formula:
                        continue
                    if actual.ctype == xlrd.XL_CELL_DATE:
                        converted = xlrd.xldate_as_datetime(actual.value, book.datemode)
                        kind, value = ('time', converted.time().isoformat()) if actual.value < 1 else ('datetime', converted.isoformat())
                    elif actual.ctype == xlrd.XL_CELL_BOOLEAN:
                        kind, value = 'boolean', bool(actual.value)
                    elif actual.ctype == xlrd.XL_CELL_ERROR:
                        kind, value = 'error', xlrd.error_text_from_code.get(actual.value, 'Excel错误')
                    elif actual.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        kind, value = 'blank', None
                    else:
                        kind, value = _value(actual.value)
                    format_string = book.format_map[book.xf_list[actual.xf_index].format_key].format_str
                    extra = dict(number_format=format_string,
                        row_hidden=bool(getattr(worksheet.rowinfo_map.get(row), 'hidden', False)),
                        column_hidden=bool(getattr(worksheet.colinfo_map.get(column), 'hidden', False)))
                    if is_formula:
                        cells.append(_cell(*coordinate, 'formula', None, formula=None, formula_evaluated=False,
                            cached_value=value, cached_type=kind, formula_record_digest=bound['formulas'][coordinate], **extra))
                        observed.add(coordinate)
                    else:
                        cells.append(_cell(*coordinate, kind, value, **extra))
            for coordinate in bound['formulas'].keys() - observed:
                cells.append(_cell(*coordinate, 'formula', None, formula=None, formula_evaluated=False,
                    cached_value=None, cached_type='unknown', formula_record_digest=bound['formulas'][coordinate]))
            merged = [f'{_column(left + 1)}{top + 1}:{_column(right)}{bottom}'
                for top, bottom, left, right in worksheet.merged_cells]
            result.append(_sheet(index, worksheet.name, state, cells, merged_ranges=merged))
        return result, dict(has_macros=has_macros, biff_version=book.biff_version)
    finally:
        book.release_resources()


def _csv(content, encoding=None):
    if content.startswith((b'PK\x03\x04', OLE_MAGIC, b'%PDF-')):
        _fail()
    candidates = []
    for candidate in ('utf-8-sig', 'utf-16' if content.startswith((b'\xff\xfe', b'\xfe\xff')) else 'gb18030', 'big5'):
        try:
            decoded = content.decode(candidate, errors='strict')
        except UnicodeError:
            continue
        if any(ord(char) < 32 and char not in '\t\r\n' for char in decoded):
            continue
        candidates.append((candidate, decoded))
        if candidate in ('utf-8-sig', 'utf-16'):
            break
    if not candidates:
        _fail('CSV编码无法读取，请用Excel另存为UTF-8 CSV后重试，原文件保留')
    chosen = next((pair for pair in candidates if pair[0] == encoding), None) if encoding else candidates[0]
    if chosen is None:
        _fail('所选CSV编码与原文件不符，请重新核对编码')
    used_encoding, decoded = chosen
    prefix = decoded.lstrip().lower()
    if prefix.startswith(('<html', '<!doctype html', '<?xml', '<workbook')):
        _fail()
    try:
        dialect = csv.Sniffer().sniff(decoded[:32768], delimiters=',;\t')
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ','  # 合法的单列文件同样保留，绝不据此猜工资布局。
    reader = csv.reader(io.StringIO(decoded, newline=''), delimiter=delimiter, strict=True)
    cells, previous_line, row_lines, count = [], 0, [], 0
    for row_number, values in enumerate(reader, 1):
        count += len(values)
        if count > MAX_CELL_RECORDS:
            _fail('CSV内容过多，请拆分文件后再读取；本次没有读取部分结果')
        row_lines.append(dict(row=row_number, line_start=previous_line + 1, line_end=reader.line_num))
        previous_line = reader.line_num
        for column, value in enumerate(values, 1):
            if value != '':
                # CSV没有类型信息：保留前导0、长编号和原金额字符串，不转成工资数字。
                kind = 'formula_text' if value.lstrip().startswith(('=', '+', '-', '@')) else 'text'
                cells.append(_cell(row_number, column, kind, value))
    status = 'DETECTED' if used_encoding in ('utf-8-sig', 'utf-16') else 'NEEDS_CONFIRMATION'
    return [_sheet(0, 'CSV', 'visible', cells, merged_ranges=[], row_lines=row_lines)], dict(
        encoding=used_encoding, encoding_candidates=[pair[0] for pair in candidates], encoding_status=status,
        delimiter=delimiter, physical_line_count=previous_line)


def _read(filename, content, encoding=None):
    if not isinstance(filename, str) or not filename or '\x00' in filename or not isinstance(content, bytes) or not content:
        _fail('请提供有内容的原始Excel或CSV文件')
    extension = PurePosixPath(filename).suffix.lower()
    if extension not in ('.xlsx', '.xls', '.csv'):
        _fail('只支持普通.xlsx、.xls和CSV文件，请检查原文件格式')
    if encoding is not None and extension != '.csv':
        _fail('只有CSV文件需要选择文字编码')
    try:
        if extension == '.xlsx':
            if not content.startswith(b'PK'):
                _fail()
            sheets, metadata = _xlsx(content)
        elif extension == '.xls':
            if not content.startswith(OLE_MAGIC):
                _fail()
            sheets, metadata = _xls(content)
        else:
            sheets, metadata = _csv(content, encoding)
    except ImportError:
        raise RuntimeError('服务器尚未安装文件读取组件，请联系管理员；原文件保留') from None
    except DocumentReadError:
        raise
    except Exception:
        # 第三方解析异常可能带工资原文/单元格，不能回传或写日志。
        _fail()
    if sum(len(sheet['cells']) for sheet in sheets) > MAX_CELL_RECORDS:
        _fail('文件内容过多，请拆分后再读取；本次没有读取部分结果')
    notices = [dict(code='LAYOUT_UNCONFIRMED', message='文件已读取，但还没有核对表头、员工和工资月份；不能据此认定已包含全部员工。')]
    if any(sheet['visibility'] != 'visible' for sheet in sheets):
        notices.append(dict(code='HIDDEN_SHEETS', message='文件有隐藏工作表，已一并列出，请核对是否包含需要采用的原资料。'))
    if any(sheet['formula_count'] for sheet in sheets):
        notices.append(dict(code='FORMULAS_UNVERIFIED', message='文件含公式或类似公式的文字，本次不执行公式；原计算结果不能直接当作已核实工资。'))
    if metadata.get('encoding_status') == 'NEEDS_CONFIRMATION':
        notices.append(dict(code='ENCODING_UNCONFIRMED', message='CSV按常见中文编码读取，请核对文字是否正确；如有乱码，请选择正确编码或另存为UTF-8 CSV。'))
    if any(sheet['read_status'] == 'UNSUPPORTED_SHEET' for sheet in sheets):
        notices.append(dict(code='NONDATA_SHEETS', message='文件有图表或其他非普通数据表，请另行核对，不能当作空工资表。'))
    if metadata.get('has_macros'):
        notices.append(dict(code='MACROS_NOT_EXECUTED', message='原文件含宏或相关内容，本次只读取普通工作表，不执行宏。'))
    if metadata.get('has_external_links'):
        notices.append(dict(code='EXTERNAL_LINKS_NOT_FOLLOWED', message='原文件含外部链接，本次不会打开外部文件或更新链接结果，请补齐原依据。'))
    return dict(policy=POLICY, format=extension[1:], content_sha256=hashlib.sha256(content).hexdigest(),
        byte_count=len(content), read_status='READABLE', review_status='NEEDS_REVIEW',
        employee_scope=None, scope_complete=False, notices=notices, sheets=sheets, **metadata)


def inspect_document(filename: str, content: bytes):
    """返回可JSON化摘要；调用方另行原样保存bytes并限制20MiB，不在本层落盘。"""
    result = _read(filename, content)
    for sheet in result['sheets']:
        sheet.pop('cells')
        sheet.pop('row_lines', None)
    return result


def read_document_rows(filename: str, content: bytes, *, sheet_index: int,
        start_row: int, end_row: int, encoding: str | None = None):
    """按inspect给出的0起工作表序号、1起原行号读取；范围包含两端，最多500行。"""
    if (type(sheet_index) is not int or type(start_row) is not int or type(end_row) is not int
            or sheet_index < 0 or start_row < 1 or end_row < start_row or end_row - start_row >= 500):
        _fail('请选择有效工作表和原行号，一次最多读取500行')
    result = _read(filename, content, encoding)
    if sheet_index >= len(result['sheets']):
        _fail('所选工作表不存在，请重新核对原文件')
    sheet = result['sheets'][sheet_index]
    if sheet['read_status'] != 'READABLE':
        _fail('这个工作表不是普通数据表，请另行核对原文件')
    lines = {row['row']: row for row in sheet.pop('row_lines', [])}
    cells = sheet.pop('cells')
    rows = []
    for number in range(start_row, end_row + 1):
        rows.append(dict(row=number, cells=[cell for cell in cells if cell['row'] == number],
            **{key: value for key, value in lines.get(number, {}).items() if key != 'row'}))
    return dict(policy=POLICY, format=result['format'], content_sha256=result['content_sha256'],
        sheet=sheet, start_row=start_row, end_row=end_row, rows=rows,
        review_status='NEEDS_REVIEW', employee_scope=None, scope_complete=False,
        **{key: result[key] for key in ('encoding', 'encoding_candidates', 'encoding_status', 'delimiter') if key in result})
