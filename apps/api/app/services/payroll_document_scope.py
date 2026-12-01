"""按真实文件和真实员工核对人员/内容范围；不是工资真实性或下载授权。"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import re
import struct
import zipfile

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.models.system import Employee
from app.services import payroll_document_reader as reader


POLICY = 'payroll-document-scope-v1'
PAYROLL = ('payroll:view_amount', 'payroll')
INSURANCE = ('insurance:view_base', 'insurance')
IDENTITY = ('employee:view_identity', 'personnel')
CONTACT = ('employee:view_contact', 'personnel')
DATES = ('employee:view_dates', 'personnel')
BANK = ('employee:view_bank', 'approval')
OTHER = ('employee:view_other_sensitive', 'personnel')

# 固定、可解释的标准列，不按包含“工资”等字样猜未知列。原件不是这里的模板也保留待核对。
COLUMNS = {
    '工号': ('employee_no', ()), '姓名': ('employee_name', ()),
    '工资月份': ('period', ()),
    **{key: ('money', (PAYROLL,)) for key in ('应发工资', '实发工资', '年度款', '基本工资',
        '奖金', '津贴', '补贴', '加班费', '扣款', '考勤扣款', '个人所得税', '个人社保', '个人公积金')},
    **{key: ('money', (INSURANCE,)) for key in ('社保基数', '公积金基数')},
    **{key: ('identity', (IDENTITY,)) for key in ('身份证号', '证件号码')},
    **{key: ('phone', (CONTACT,)) for key in ('手机号', '联系电话')},
    '邮箱': ('email', (CONTACT,)),
    **{key: ('date', (DATES,)) for key in ('出生日期', '入职日期', '离职日期')},
    '银行账号': ('bank', (BANK,)),
    **{key: ('free_text', (CONTACT,)) for key in ('地址', '紧急联系人')},
    # 自由填写内容可能带其他人信息；只识别类型，不据此声明已完整核清人员。
    **{key: ('free_text', (OTHER,)) for key in ('备注', '上一家单位')},
}
NUMERIC = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z')
SAFE_SHEET_NAME = re.compile(r'(?:(?:[0-9]{4}[-年](?:0[1-9]|1[0-2])月?)?工资(?:表|明细)|隐藏工资表)\Z')


def _requirements(values):
    return [dict(code=code, context=context) for code, context in sorted(set(values))]


def _issue(code, message, sheet_index=None, row=None, column=None):
    value = dict(code=code, message=message)
    value.update({key: item for key, item in dict(sheet_index=sheet_index, row=row, column=column).items() if item is not None})
    return value


def _employee_number(cell):
    # 必须是原文字工号。数字格式/姓名都不能用于补回前导0或猜系统员工。
    if cell and cell['kind'] == 'text' and isinstance(cell['value'], str):
        value = cell['value']
        if value and value == value.strip() and len(value) <= 32 and not any(ord(c) < 32 for c in value):
            return value
    return None


def _valid(cell, kind):
    if cell['kind'] in ('formula', 'error'):
        return False
    value = cell['value']
    if not isinstance(value, str):
        return False
    if kind == 'money':
        if cell['kind'] not in ('number', 'text', 'formula_text') or not NUMERIC.fullmatch(value):
            return False
        try:
            return Decimal(value).is_finite()
        except InvalidOperation:
            return False
    if kind == 'phone' and cell['kind'] in ('text', 'formula_text'):
        return bool(re.fullmatch(r'[+0-9][0-9 ()-]{3,31}', value))
    if cell['kind'] != 'text' and kind != 'date':
        return False
    if kind == 'period':
        return bool(re.fullmatch(r'[0-9]{4}-(?:0[1-9]|1[0-2])', value))
    if kind == 'identity':
        return bool(re.fullmatch(r'[A-Za-z0-9-]{5,32}', value))
    if kind == 'email':
        return bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value))
    if kind == 'bank':
        return bool(re.fullmatch(r'[0-9]{6,32}', value))
    if kind == 'date':
        try:
            if cell['kind'] in ('datetime', 'date'):
                datetime.fromisoformat(value) if 'T' in value else date.fromisoformat(value)
            elif cell['kind'] == 'text':
                date.fromisoformat(value)
            else:
                return False
            return True
        except ValueError:
            return False
    return False


def _rows(parsed):
    plans, numbers, issues = [], set(), []
    for sheet in parsed['sheets']:
        index = sheet['index']
        if sheet['read_status'] != 'READABLE' or sheet['kind'] != 'worksheet':
            issues.append(_issue('NONDATA_SHEET', '文件有非普通数据表，人员和内容范围还不能完整核对。', index))
            continue
        grouped = {}
        for cell in sheet['cells']:
            grouped.setdefault(cell['row'], {})[cell['column']] = cell
        if not grouped:
            continue
        header_row = min(grouped)
        header = grouped[header_row]
        names = [cell['value'] if cell['kind'] == 'text' else None for cell in header.values()]
        if len(names) != len(set(names)) or '工号' not in names:
            issues.append(_issue('UNKNOWN_LAYOUT', '这张表没有可明确识别的标准工号表头，请先核对原布局。', index, header_row))
            for row in grouped:
                plans.append(dict(sheet_index=index, row=row, kind='data', employee_no=None,
                    cells=grouped[row], columns={}, complete=False, association_possible=False))
            continue
        columns = {column: COLUMNS.get(cell['value']) if cell['kind'] == 'text' else None for column, cell in header.items()}
        known_columns = {column: definition for column, definition in columns.items() if definition is not None}
        unknown = set(columns) - set(known_columns)
        if unknown:
            issues.append(_issue('UNKNOWN_COLUMNS', '这张表有尚未分类的列，不能当作已完整核清的工资表。', index, header_row))
        number_column = next(column for column, definition in known_columns.items() if definition[0] == 'employee_no')
        plans.append(dict(sheet_index=index, row=header_row, kind='header', employee_no=None,
            cells=header, columns=known_columns, complete=not unknown, association_possible=False))
        if sheet['merged_ranges']:
            issues.append(_issue('MERGED_LAYOUT', '这张表有合并单元格，请核对是否影响每行工号与内容的对应。', index))
        for row, cells in sorted(grouped.items()):
            if row == header_row:
                continue
            number = _employee_number(cells.get(number_column))
            if number is not None:
                numbers.add(number)
            plans.append(dict(sheet_index=index, row=row, kind='data', employee_no=number,
                cells=cells, columns=known_columns,
                complete=not unknown and not sheet['merged_ranges'] and not (set(cells) - set(columns)),
                association_possible=not sheet['merged_ranges']))
    return plans, numbers, issues


def _plain_xlsx(parsed, content):
    """整件范围只认可严格的纯单元格子集。任何未解释的OOXML内容都保留待核对。"""
    from defusedxml.ElementTree import fromstring, iterparse

    problems = []
    def pending(code, message):
        if not any(item['code'] == code for item in problems):
            problems.append(_issue(code, message))

    allowed_parts = {'[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml',
        'xl/_rels/workbook.xml.rels', 'xl/styles.xml', 'xl/sharedStrings.xml'}
    allowed_tags = {
        'Types', 'Default', 'Override', 'Relationships', 'Relationship',
        'workbook', 'workbookPr', 'bookViews', 'workbookView', 'sheets', 'sheet', 'calcPr', 'fileVersion',
        'worksheet', 'dimension', 'sheetViews', 'sheetView', 'selection', 'pane', 'sheetFormatPr',
        'cols', 'col', 'sheetData', 'row', 'c', 'v', 'is', 't',
        'sst', 'si', 'r', 'rPr', 'phoneticPr',
        'styleSheet', 'numFmts', 'numFmt', 'fonts', 'font', 'name', 'sz', 'b', 'i', 'u', 'strike',
        'color', 'family', 'scheme', 'charset', 'fills', 'fill', 'patternFill', 'fgColor', 'bgColor',
        'borders', 'border', 'left', 'right', 'top', 'bottom', 'diagonal', 'cellStyleXfs', 'cellXfs',
        'xf', 'alignment', 'protection', 'cellStyles', 'cellStyle', 'tableStyles',
        'pageMargins', 'pageSetup', 'printOptions', 'autoFilter',
    }
    safe_attribute_values = {
        'name': {'Arial', 'Calibri', '宋体', '等线', 'Normal'},
        'val': {'minor', 'major', 'none', 'single', 'double', 'baseline', 'superscript', 'subscript',
            'Arial', 'Calibri', '宋体', '等线'},
        'scheme': {'minor', 'major'}, 'patternType': {'none', 'gray125', 'solid'},
        'horizontal': {'general', 'left', 'right', 'center', 'fill', 'justify', 'centerContinuous', 'distributed'},
        'vertical': {'top', 'bottom', 'center', 'justify', 'distributed'},
        'state': {'visible', 'hidden', 'veryHidden'}, 't': {'s', 'n', 'inlineStr', 'str', 'b', 'e', 'd'},
        'pane': {'bottomRight', 'topRight', 'bottomLeft', 'topLeft'},
        'activePane': {'bottomRight', 'topRight', 'bottomLeft', 'topLeft'},
        'orientation': {'portrait', 'landscape'}, 'appName': {'xl'},
        'formatCode': {'0', '0.00', '0.0000', '#,##0', '#,##0.00', 'yyyy-mm', 'yyyy-mm-dd',
            'YYYY-MM-DD', 'mm-dd-yy', 'yyyy/m/d', 'h:mm:ss', 'General'},
    }
    numeric_attributes = {'count', 'uniqueCount', 'numFmtId', 'fontId', 'fillId', 'borderId', 'xfId',
        'builtinId', 'size', 'outlineLevel', 'ht', 'customHeight', 'customFormat', 'hidden', 's',
        'r', 'min', 'max', 'width', 'customWidth', 'style', 'bestFit', 'collapsed', 'thickTop',
        'thickBot', 'sheetId', 'activeTab', 'firstSheet', 'visibility', 'xWindow', 'yWindow',
        'windowWidth', 'windowHeight', 'tabRatio', 'showSheetTabs', 'showHorizontalScroll',
        'showVerticalScroll', 'calcId', 'fullCalcOnLoad', 'forceFullCalc', 'date1904',
        'applyNumberFormat', 'applyFont', 'applyFill', 'applyBorder', 'applyAlignment', 'applyProtection',
        'textRotation', 'wrapText', 'shrinkToFit', 'indent', 'relativeIndent', 'justifyLastLine',
        'locked', 'readingOrder', 'theme', 'indexed', 'tint', 'auto', 'defaultColWidth',
        'defaultRowHeight', 'baseColWidth', 'zeroHeight', 'thickBottom', 'outlineLevelRow',
        'outlineLevelCol', 'showGridLines', 'showRowColHeaders', 'showZeros', 'tabSelected',
        'workbookViewId', 'zoomScale', 'zoomScaleNormal', 'xSplit', 'ySplit', 'top', 'bottom',
        'left', 'right', 'header', 'footer', 'paperSize', 'scale', 'fitToWidth', 'fitToHeight',
        'copies', 'firstPageNumber', 'useFirstPageNumber', 'horizontalDpi', 'verticalDpi',
        'pageOrder', 'blackAndWhite', 'draft', 'cellComments', 'usePrinterDefaults',
        'horizontalCentered', 'verticalCentered', 'headings', 'gridLines', 'gridLinesSet',
        'filterMode', 'showOutlineSymbols', 'lastEdited', 'lowestEdited', 'rupBuild',
        'showFirstColumn', 'showLastColumn', 'showRowStripes', 'showColumnStripes'}
    allowed_namespaces = {'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
        'http://schemas.openxmlformats.org/package/2006/content-types',
        'http://schemas.openxmlformats.org/package/2006/relationships'}
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = set(archive.namelist())
        # 除工作表外，ZIP批注、额外区或拼接的尾部同样可能留下其他人员资料。
        end = content.rfind(b'PK\x05\x06')
        pure_container = end >= 0 and end + 22 == len(content)
        if pure_container:
            _, disk, directory_disk, disk_count, count, size, directory, comment = struct.unpack_from('<4s4H2IH', content, end)
            pure_container = not (disk or directory_disk or comment) and disk_count == count == len(archive.infolist()) and directory + size == end
            cursor = 0
            for info in sorted(archive.infolist(), key=lambda item: item.header_offset):
                if info.header_offset != cursor or info.comment or info.extra or info.flag_bits & 8:
                    pure_container = False
                    break
                local = struct.unpack_from('<4s5H3I2H', content, cursor)
                if local[0] != b'PK\x03\x04' or local[10]:
                    pure_container = False
                    break
                cursor += 30 + local[9] + local[10] + info.compress_size
            pure_container = pure_container and cursor == directory
            if pure_container:
                for _ in range(count):
                    if content[cursor:cursor + 4] != b'PK\x01\x02':
                        pure_container = False
                        break
                    filename_size, extra_size, comment_size = struct.unpack_from('<3H', content, cursor + 28)
                    if extra_size or comment_size:
                        pure_container = False
                        break
                    cursor += 46 + filename_size
                pure_container = pure_container and cursor == end
        if not pure_container:
            pending('CONTAINER_EXTRAS_UNREVIEWED', '原文件容器还保留附加内容或批注，整份原件仍需核对。')
        sheets = {name for name in names if re.fullmatch(r'xl/worksheets/sheet[0-9]+\.xml', name)}
        for name in names - allowed_parts - sheets:
            pending('ANCILLARY_PARTS_UNREVIEWED', '原文件还含批注、属性、图片、对象或其他附加内容，整份原件暂不能按员工范围开放。')
        used_strings, shared_strings = set(), None
        workbook = fromstring(archive.read('xl/workbook.xml'))
        relationships = fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        relations = {node.attrib['Id']: node.attrib['Target'] for node in relationships}
        import posixpath
        referenced_sheets = set()
        for node in workbook.findall('s:sheets/s:sheet', reader.NS):
            target = relations[node.attrib[f'{{{reader.NS["r"]}}}id']]
            referenced_sheets.add(target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl', target)))
        if sheets != referenced_sheets:
            pending('UNLISTED_SHEET_CONTENT', '原文件有未列入当前工作表清单的内容，整份原件仍需核对。')
        for name in sorted(names & (allowed_parts | sheets)):
            raw_xml = archive.read(name)
            try:
                text_xml = raw_xml.decode('utf-8-sig')
                declared = re.search(r'encoding\s*=\s*["\']([^"\']+)', text_xml[:256])
                if '\x00' in text_xml or declared and declared[1].lower() not in ('utf-8', 'utf8'):
                    pending('XML_ENCODING_UNREVIEWED', '原文件的附加格式编码还未完整核清，整份原件仍需核对。')
            except UnicodeError:
                pending('XML_ENCODING_UNREVIEWED', '原文件的附加格式编码还未完整核清，整份原件仍需核对。')
            if b'<!--' in raw_xml or re.search(br'<\?(?!xml(?:\s|\?>))', raw_xml):
                pending('XML_ANNOTATIONS_UNREVIEWED', '原文件还保留额外注释内容，整份原件仍需核对。')
            for _, (prefix, uri) in iterparse(io.BytesIO(raw_xml), events=('start-ns',)):
                if prefix not in ('', 'r') or uri not in allowed_namespaces | {reader.NS['r']}:
                    pending('XML_NAMESPACE_UNREVIEWED', '原文件有尚未核清的格式扩展内容，整份原件仍需核对。')
            root = fromstring(raw_xml)
            parents = {child: parent for parent in root.iter() for child in parent}
            if name in sheets:
                for cell in root.findall('s:sheetData/s:row/s:c', reader.NS):
                    if cell.attrib.get('t') == 's':
                        value = cell.find('s:v', reader.NS)
                        if value is not None and value.text is not None:
                            used_strings.add(int(value.text))
            if name == 'xl/sharedStrings.xml':
                shared_strings = list(root.findall('s:si', reader.NS))
            for node in root.iter():
                namespace, _, tag = node.tag[1:].partition('}') if node.tag.startswith('{') else ('', '', node.tag)
                if namespace not in allowed_namespaces or tag not in allowed_tags:
                    pending('NONCELL_CONTENT_UNREVIEWED', '原文件含尚未核清的非单元格内容，整份原件暂不能按员工范围开放。')
                    continue
                if tag in ('worksheet', 'sst', 'workbook', 'styleSheet', 'Types', 'Relationships') and node is not root:
                    pending('NESTED_CONTENT_UNREVIEWED', '原文件含未对应当前工资表的附加结构，整份原件仍需核对。')
                if tag == 'worksheet' and name not in referenced_sheets or tag == 'sst' and name != 'xl/sharedStrings.xml':
                    pending('UNLISTED_SHEET_CONTENT', '原文件有未列入当前工作表清单的内容，整份原件仍需核对。')
                text_parents = {'t': {'si', 'is', 'r'}, 'v': {'c'}, 'is': {'c'}, 'si': {'sst'},
                    'r': {'si', 'is'}, 'c': {'row'}, 'row': {'sheetData'}, 'sheetData': {'worksheet'}}
                if tag in text_parents:
                    parent = parents.get(node)
                    if parent is None or parent.tag.rsplit('}', 1)[-1] not in text_parents[tag]:
                        pending('UNMAPPED_XML_CONTENT', '原文件还有不在标准工资单元格内的文字或数据，整份原件仍需核对。')
                if node.text and node.text.strip() and tag not in ('t', 'v'):
                    pending('NONCELL_TEXT_UNREVIEWED', '原文件有不在已核对工资行内的文字，整份原件仍需核对。')
                if node.tail and node.tail.strip():
                    pending('NONCELL_TEXT_UNREVIEWED', '原文件有不在已核对工资行内的文字，整份原件仍需核对。')
                for raw_key, value in node.attrib.items():
                    key = raw_key.rsplit('}', 1)[-1]
                    if tag in ('Types', 'Default', 'Override', 'Relationships', 'Relationship'):
                        # 关系/类型值另按路径和固定标准类型核对，不能借此隐藏任意附加字符串。
                        if key in ('Id',):
                            good = bool(re.fullmatch(r'rId[0-9]+', value))
                        elif key in ('Target', 'PartName'):
                            target = value.lstrip('/')
                            good = target in (allowed_parts | sheets) or 'xl/' + target in (allowed_parts | sheets)
                        elif key == 'Extension':
                            good = value in ('xml', 'rels')
                        elif key in ('Type', 'ContentType'):
                            good = value in {
                                'http://schemas.openxmlformats.org/officeDocument/2006/relationships/' + suffix
                                for suffix in ('officeDocument', 'worksheet', 'styles', 'sharedStrings')} | {
                                'application/xml', 'application/vnd.openxmlformats-package.relationships+xml'}
                            good = good or value in ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml',
                                'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml',
                                'application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml',
                                'application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml')
                        else:
                            good = False
                    elif tag == 'sheet' and key == 'name':
                        good = bool(SAFE_SHEET_NAME.fullmatch(value))
                    elif key in ('id', 'Id'):
                        good = bool(re.fullmatch(r'rId[0-9]+', value))
                    elif key in ('ref', 'sqref', 'activeCell', 'topLeftCell'):
                        good = bool(re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]*(?::[A-Z]{1,3}[1-9][0-9]*)?(?: [A-Z]{1,3}[1-9][0-9]*(?::[A-Z]{1,3}[1-9][0-9]*)?)*', value))
                    elif key == 'r' and tag == 'c':
                        good = bool(re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]*', value))
                    elif key == 'spans':
                        good = bool(re.fullmatch(r'[0-9]+:[0-9]+', value))
                    elif key == 'rgb':
                        good = bool(re.fullmatch(r'[0-9A-Fa-f]{8}', value))
                    elif key == 'space':
                        good = value == 'preserve'
                    elif key in numeric_attributes or key == 'val':
                        good = bool(NUMERIC.fullmatch(value)) or value in ('true', 'false') or value in safe_attribute_values.get(key, set())
                    else:
                        good = value in safe_attribute_values.get(key, set())
                    if not good:
                        pending('EXTRA_ATTRIBUTES_UNREVIEWED', '原文件含尚未核清的格式或属性内容，整份原件仍需核对。')
        if shared_strings is not None and used_strings != set(range(len(shared_strings))):
            pending('UNUSED_TEXT_UNREVIEWED', '原文件保留了未用于当前工资行的文字，可能涉及其他人员，整份原件仍需核对。')
    return problems


async def review_document_scope(db, *, filename: str, content: bytes):
    """内部只读接口；调用端先核功能，回传/下载前仍须重核真实登录和每项权限。"""
    parsed = await run_in_threadpool(reader._read, filename, content)
    plans, numbers, issues = await run_in_threadpool(_rows, parsed)
    employees = []
    ordered = sorted(numbers)
    with db.no_autoflush:
        for start in range(0, len(ordered), 500):
            employees.extend((await db.scalars(select(Employee).where(Employee.employee_no.in_(ordered[start:start + 500]))
                .execution_options(populate_existing=True))).all())
    by_number = {employee.employee_no: employee for employee in employees}
    output, known_ids, required = [], set(), set()
    for plan in plans:
        employee = by_number.get(plan['employee_no']) if plan['kind'] == 'data' else None
        association = bool(employee is not None and plan['association_possible']
            and parsed.get('encoding_status') != 'NEEDS_CONFIRMATION')
        for column, definition in plan['columns'].items():
            if definition[0] == 'employee_name' and plan['kind'] == 'data':
                cell = plan['cells'].get(column)
                if cell is None or cell['kind'] != 'text' or employee is None or cell['value'] != employee.name:
                    association = False
        complete = plan['complete'] and (plan['kind'] == 'header' or association)
        allowed, requirements, cell_requirements = [], set(), {}
        if plan['kind'] == 'data' and employee is None:
            issues.append(_issue('EMPLOYEE_UNRESOLVED', '这行工号不能与系统员工明确对应，请核对原工号，不能按姓名猜测。', plan['sheet_index'], plan['row']))
        if employee is not None:
            known_ids.add(employee.id)
        for column, cell in plan['cells'].items():
            definition = plan['columns'].get(column)
            valid = definition is not None
            if valid:
                kind, needs = definition
                if plan['kind'] == 'data':
                    valid = association and (
                        (_employee_number(cell) == employee.employee_no) if kind == 'employee_no' else
                        (cell['kind'] == 'text' and cell['value'] == employee.name) if kind == 'employee_name' else _valid(cell, kind))
                if valid:
                    allowed.append(cell['coordinate'])
                    requirements.update(needs)
                    cell_requirements[cell['coordinate']] = _requirements(needs)
            if not valid:
                complete = False
                issues.append(_issue('CELL_UNREVIEWED', '这格内容、类型或归属尚未核清，本次不能作为已核对内容直接显示。', plan['sheet_index'], plan['row'], column))
        required.update(requirements)
        output.append(dict(sheet_index=plan['sheet_index'], row=plan['row'],
            employee_id=employee.id if employee is not None else None, kind=plan['kind'],
            row_complete=bool(complete), row_association_complete=association,
            allowed_coordinates=sorted(allowed), cell_content_requirements=dict(sorted(cell_requirements.items())),
            content_requirements=_requirements(requirements)))
    row_complete = bool(known_ids) and bool(output) and all(row['row_complete'] for row in output)
    if any(issue['code'] == 'NONDATA_SHEET' for issue in issues):
        row_complete = False
    if parsed.get('encoding_status') == 'NEEDS_CONFIRMATION':
        row_complete = False
        issues.append(_issue('ENCODING_UNCONFIRMED', 'CSV的中文编码还需核对；请提供UTF-8 CSV后再核对完整范围。'))
    original_issues = []
    if parsed['format'] == 'xlsx':
        try:
            original_issues = await run_in_threadpool(_plain_xlsx, parsed, content)
        except Exception:
            # 额外部分可能不被普通读取器采用；未知结构/异常不含原文地保留待核对。
            # 只包附件审计，不包真实员工查询，更不把数据库故障当成已核对。
            original_issues = [_issue('ANCILLARY_PARSE_UNREVIEWED', '原文件的附加内容暂不能完整核清，已识别工资行保留，整份原件仍需核对。')]
    elif parsed['format'] == 'xls':
        original_issues = [_issue('XLS_NONCELL_CONTENT_UNREVIEWED', '旧版Excel的批注、对象及其他非单元格内容尚未完整核清；可核对已识别工资行，整份原件仍不自动开放。')]
    original_complete = row_complete and not original_issues
    reference = [dict(id=row.id, employee_no=row.employee_no, name=row.name,
        department_id=row.department_id, status=row.status) for row in sorted(employees, key=lambda row: row.id)]
    digest = hashlib.sha256(json.dumps(reference, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return dict(policy=POLICY, content_sha256=parsed['content_sha256'], format=parsed['format'],
        status='CHECKED' if original_complete else 'NEEDS_REVIEW',
        row_scope_complete=row_complete, row_employee_ids=sorted(known_ids), identified_employee_ids=sorted(known_ids),
        row_content_requirements=_requirements(required), rows=output,
        original_scope_complete=original_complete, original_employee_ids=sorted(known_ids) if original_complete else [],
        original_content_requirements=_requirements(required) if original_complete else [],
        employee_reference_digest=digest, download_authorized=False, issues=issues, original_issues=original_issues)
