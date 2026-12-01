"""将已验签的外部工资版本与实际保管原件核对关联；不提交、不改旧经济资料。"""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hmac
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from app.models.legacy_payroll import LegacyPayrollEmployee, LegacyPayrollWage, LegacyPayrollWageVersion
from app.models.legacy_payroll_document import LegacyPayrollDocumentCell, LegacyPayrollDocumentLink
from app.models.payroll_source_document import PayrollSourceDocument
from app.models.system import Employee
from app.services import legacy_payroll_sources as legacy
from app.services import payroll_document_reader as reader
from app.services.annual_payment_ledger import signed
from app.services.payroll_source_documents import PayrollDocumentError, original_bytes


POLICY = 'legacy-payroll-document-link-v1'
ANCHOR = {'sheet_index', 'row', 'employee_number_kind', 'employee_number_coordinate', 'period_coordinate'}
HEADERS = {
    'gross_income': {'应发工资', '税前收入合计'}, 'net_paid': {'实发工资', '实发金额'},
    'income_tax': {'个人所得税', '个税'}, 'si_employee': {'个人社保'}, 'hf_employee': {'个人公积金'},
}


class LegacyPayrollDocumentLinkError(legacy.LegacyPayrollSourceError):
    pass


def _fail(message='原工资与原件暂不能完整核对，请补齐原资料；原工资和原件保留'):
    raise LegacyPayrollDocumentLinkError(message)


def _shape(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        _fail('原件具体位置没有填完整，请逐项核对原工作表、行和项目位置')


def _id(value):
    if type(value) is not int or value < 1:
        _fail('原工资版本编号不正确，请重新读取原记录')
    return value


async def _source(db, version_id):
    row = await db.get(LegacyPayrollWageVersion, _id(version_id), populate_existing=True)
    root = await db.get(LegacyPayrollWage, row.wage_id, populate_existing=True) if row is not None else None
    mapping = await db.get(LegacyPayrollEmployee, root.mapping_id, populate_existing=True) if root is not None else None
    if row is None or root is None or mapping is None:
        _fail('原工资或员工对应记录不存在，请先核对来源；已保管原件保留')
    versions = await legacy._wage_history(db, root, mapping)
    mappings = await legacy._mapping_history(db, mapping)
    # 旧签名完整与细项可读取是两回事；缺原细项须待核对，不能在取键时变成500。
    try:
        snapshot = row.snapshot
        _shape(snapshot['document'], {'digest', 'reference', 'locator'})
        legacy._validated(legacy.rules._digest, snapshot['document']['digest'], '原文件摘要')
        legacy._text(snapshot['document']['reference'], '旧原文件位置')
        legacy._text(snapshot['document']['locator'], '旧原文件具体位置')
        rebuilt = legacy._snapshot(dict(period=snapshot['period'],
            gross_income=snapshot['original_income']['gross_income'], net_paid=snapshot['original_income']['net_paid'],
            income_items=snapshot['original_income']['items'],
            **{key: snapshot['original_tax'][key] for key in ('income_tax', 'si_employee', 'hf_employee')},
            tax_reference=snapshot['original_tax']['reference'], mapping_reference=snapshot['mapping_reference'],
            review_reference=snapshot['hr_review']['reference'], reason=snapshot['hr_review']['reason'],
            import_batch=snapshot['import_batch'], no_annual_income=snapshot['no_annual_income']),
            snapshot['document'], row.created_by)
        if rebuilt != snapshot or any(Decimal(getattr(row, key)) != Decimal(
            snapshot['original_income'][key] if key in ('gross_income', 'net_paid') else snapshot['original_tax'][key])
            for key in ('gross_income', 'net_paid', 'income_tax', 'si_employee', 'hf_employee')):
            _fail()
        if row.annual_income != sum((Decimal(item['amount']) for item in snapshot['original_income']['items']
                if item['purpose'] == 'annual_concentrated'), Decimal(0)):
            _fail()
    except (KeyError, TypeError, InvalidOperation, legacy.LegacyPayrollSourceError):
        _fail('原工资缺少可完整核对的收入或税费细项，请补齐原资料；旧记录和原件保留')
    employee = await db.get(Employee, row.employee_id, populate_existing=True)
    if employee is None:
        _fail('原工资对应的员工不存在，请联系HR核对')
    current = row.id == versions[-1].id and row.mapping_version_id == mappings[-1].id
    return root, mapping, row, employee, current


def _positions(value, source):
    _shape(value, {'wage', 'items'})
    _shape(value['wage'], ANCHOR | {'amounts'})
    _shape(value['wage']['amounts'], HEADERS)
    for position in value['wage']['amounts'].values():
        _shape(position, {'coordinate', 'label_coordinate'})
    if not isinstance(value['items'], list) or len(value['items']) > 1000:
        _fail('请逐项填写原收入项目的位置，不能只关联一笔合计')
    expected = {(item['item_key'], item['original_item_id']) for item in source.snapshot['original_income']['items']}
    seen = set()
    for item in value['items']:
        _shape(item, ANCHOR | {'item_key', 'original_item_id', 'identity_kind', 'identity_coordinate', 'amount_coordinate'})
        if not all(isinstance(item[key], str) for key in ('item_key', 'original_item_id', 'identity_kind')):
            _fail('原收入项目编号不正确，请重新读取原项目后核对位置')
        identity = item['item_key'], item['original_item_id']
        if identity in seen or identity not in expected or item['identity_kind'] not in ('label', 'original_item_id'):
            _fail('原收入项目的位置有遗漏、重复或与原项目不符，请逐项重新核对')
        seen.add(identity)
    if seen != expected:
        _fail('请补齐所有原收入项目的位置；明确没有年度款也不能省略原普通收入')
    clean = deepcopy(value)
    clean['items'].sort(key=lambda item: item['item_key'])
    for anchor in [clean['wage'], *clean['items']]:
        if (type(anchor['sheet_index']) is not int or anchor['sheet_index'] < 0
                or type(anchor['row']) is not int or anchor['row'] < 1
                or anchor['employee_number_kind'] not in ('original', 'system')):
            _fail('请选择明确的原工作表、行号和工号类型')
        coordinates = [anchor['employee_number_coordinate'], anchor['period_coordinate']]
        if 'amounts' in anchor:
            coordinates.extend(value for position in anchor['amounts'].values() for value in position.values())
        else:
            coordinates.extend([anchor['identity_coordinate'], anchor['amount_coordinate']])
        for coordinate in coordinates:
            if not isinstance(coordinate, str):
                _fail('原单元格坐标不正确，请重新选择实际位置')
            try:
                reader._position(coordinate)
            except ValueError:
                _fail('原单元格坐标不正确，请重新选择实际位置')
    return clean


def _proof(parsed, positions, *, root, mapping, source, system_number, document):
    if parsed.get('encoding_status') == 'NEEDS_CONFIRMATION':
        _fail('CSV文字编码还未核清，请先核对原编码，不能直接关联为已核对原件')
    if document.blob_digest != source.snapshot['document']['digest'] or parsed['content_sha256'] != document.blob_digest:
        _fail('这份原件的内容与旧工资留存的文件记录不一致，请先核对原文件；如有更正，请另存工资来源新记录')
    cells = {(sheet['index'], cell['coordinate']): cell for sheet in parsed['sheets'] for cell in sheet['cells']}
    chosen, amounts = {}, set()

    def cell(index, coordinate):
        if type(index) is not int or index < 0 or index >= len(parsed['sheets']) or not isinstance(coordinate, str):
            _fail()
        try:
            reader._position(coordinate)
        except ValueError:
            _fail('原单元格位置不正确，请重新核对原工作表和行列')
        value = cells.get((index, coordinate))
        if value is None or value['kind'] in ('formula', 'error'):
            _fail('原位置没有可核对的值，或含公式、错误值，请先补齐可靠原细项')
        chosen[index, coordinate] = dict(sheet_index=index,
            **{key: value[key] for key in ('row', 'column', 'coordinate', 'kind', 'value')})
        return value

    def text(index, coordinate, expected):
        value = cell(index, coordinate)
        if value['kind'] != 'text' or value['value'] != expected:
            _fail('原工号、工资月份或项目位置与已核对来源不一致，请重新核对，不能按姓名猜测')
        return value

    def anchor(value):
        index, row = value['sheet_index'], value['row']
        number = mapping.employee_key if value['employee_number_kind'] == 'original' else system_number
        if reader._position(value['employee_number_coordinate'])[0] != row:
            _fail('工号须来自该条工资实际所在行，不能沿用另一行工号')
        text(index, value['employee_number_coordinate'], number)
        text(index, value['period_coordinate'], source.period)
        if parsed['sheets'][index]['merged_ranges']:
            _fail('原工作表存在合并位置，尚不能可靠核对逐行归属，请先补齐明确原细项')

    def money(value, coordinate, expected):
        index = value['sheet_index']
        actual = cell(index, coordinate)
        if actual['row'] != value['row'] or actual['kind'] not in ('number', 'text', 'formula_text'):
            _fail('金额必须来自已明确对应工号的原工资行，不能取另一行或公式结果')
        raw = actual['value']
        if not isinstance(raw, str) or not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', raw):
            _fail('原金额不是可直接核对的数字，请补齐原细项，不能计算公式或猜数')
        try:
            number = Decimal(raw)
        except InvalidOperation:
            _fail()
        if not number.is_finite() or number != Decimal(expected):
            _fail('原件金额与旧工资已核对金额不一致，请另存更正来源，不能覆盖旧记录')
        amounts.add((index, coordinate))
        return actual

    anchor(positions['wage'])
    summary_coordinates = set()
    for field, position in positions['wage']['amounts'].items():
        expected = source.snapshot['original_income'][field] if field in ('gross_income', 'net_paid') else source.snapshot['original_tax'][field]
        actual = money(positions['wage'], position['coordinate'], expected)
        label = cell(positions['wage']['sheet_index'], position['label_coordinate'])
        if label['kind'] != 'text' or label['value'] not in HEADERS[field] or label['column'] != actual['column']:
            _fail('金额列的原表头与工资项目不符，请核对原列，不能只选一个相同数字')
        identity = positions['wage']['sheet_index'], position['coordinate']
        if identity in summary_coordinates:
            _fail('总额和税费必须各自核对实际位置，不能重复指向同一个金额格')
        summary_coordinates.add(identity)
    originals = {item['item_key']: item for item in source.snapshot['original_income']['items']}
    item_coordinates = set()
    for item in positions['items']:
        anchor(item)
        original = originals[item['item_key']]
        actual = money(item, item['amount_coordinate'], original['amount'])
        identity = item['sheet_index'], item['amount_coordinate']
        if identity in item_coordinates:
            _fail('两个原收入项目不能重复采用同一个原金额格，请核对各项目原位置')
        item_coordinates.add(identity)
        label = text(item['sheet_index'], item['identity_coordinate'], original[item['identity_kind']])
        if label['row'] != item['row'] and label['column'] != actual['column']:
            _fail('原项目表头必须对应金额所在列，或来自该条原项目实际所在行')
    evidence = dict(policy=POLICY, employee_id=source.employee_id, wage_id=root.id,
        wage_version_id=source.id, source_digest=source.digest, original_identity=deepcopy(root.original_identity),
        mapping_version_id=source.mapping_version_id, original_employee_key=mapping.employee_key,
        system_employee_number=system_number if any(anchor['employee_number_kind'] == 'system'
            for anchor in [positions['wage'], *positions['items']]) else None,
        period=source.period, document_id=str(document.id),
        document_digest=document.blob_digest, file_format=document.file_format,
        cells=[chosen[key] for key in sorted(chosen)], amount_cells=[dict(sheet_index=index, coordinate=coordinate)
            for index, coordinate in sorted(amounts)])
    return evidence


def _values(row):
    if not isinstance(row.created_at, datetime) or row.created_at.tzinfo is None:
        _fail('原件关联历史的时间无法核对，请联系HR检查，原记录保留')
    value = {key: deepcopy(getattr(row, key)) for key in ('wage_version_id', 'wage_id', 'employee_id',
        'source_digest', 'document_digest', 'version', 'previous_id', 'previous_digest',
        'positions', 'evidence', 'request_key', 'reason', 'created_by')}
    return dict(policy=POLICY, **value, document_id=str(row.document_id), created_at=legacy._time(row.created_at))


async def _history(db, source):
    rows = list((await db.scalars(select(LegacyPayrollDocumentLink).where(
        LegacyPayrollDocumentLink.wage_version_id == source.id).order_by(LegacyPayrollDocumentLink.version)
        .execution_options(populate_existing=True))).all())
    previous = None
    for version, row in enumerate(rows, 1):
        if (row.version != version or row.wage_id != source.wage_id or row.employee_id != source.employee_id
                or row.source_digest != source.digest or row.previous_id != (previous.id if previous else None)
                or row.previous_digest != (previous.digest if previous else None)
                or not hmac.compare_digest(row.digest, signed(_values(row)))):
            _fail('原件关联历史无法完整核对，请联系HR检查，原工资和原件保留')
        previous = row
    return rows


async def _document(db, document_id):
    if not isinstance(document_id, UUID):
        _fail('原件编号不正确，请从已保管的原件清单重新选择')
    document = await db.get(PayrollSourceDocument, document_id, populate_existing=True)
    if document is None:
        _fail('已保管原件不存在，请联系原件保管人核对；不能只凭旧摘要关联')
    try:
        body = await original_bytes(db, document)
    except PayrollDocumentError as exc:
        raise LegacyPayrollDocumentLinkError(str(exc)) from None
    parsed = await run_in_threadpool(reader._read, document.original_name, body)
    if parsed['format'] != document.file_format:
        _fail('原件登记格式与实际文件不符，请联系原件保管人核对')
    return document, parsed


async def link_external_wage_document(db, *, wage_version_id, expected_wage_digest, document_id,
        positions, actor_id, request_key, reason, expected_previous_digest=None):
    """来源写闸须先于员工等业务锁；本函数仅追加，调用端末端复核权限并提交。"""
    if db.new or db.dirty or db.deleted:
        _fail('请先完成本次其他资料保存，再核对原件关联')
    await legacy.lock_sources(db)
    await legacy._actor(db, actor_id)
    root, mapping, source, employee, _ = await _source(db, wage_version_id)
    if expected_wage_digest != source.digest:
        _fail('原工资的核对资料已变化，请刷新原记录后再核对')
    request_key, reason = legacy._text(request_key, '关联处理编号', 128), legacy._text(reason, '原件关联核对说明')
    clean = _positions(positions, source)
    document, parsed = await _document(db, document_id)
    evidence = await run_in_threadpool(_proof, parsed, clean, root=root, mapping=mapping,
        source=source, system_number=employee.employee_no, document=document)
    rows = await _history(db, source)
    replay = await db.scalar(select(LegacyPayrollDocumentLink).where(LegacyPayrollDocumentLink.request_key == request_key)
        .execution_options(populate_existing=True))
    if replay is not None:
        if (replay.wage_version_id != source.id or replay.document_id != document.id or replay.created_by != actor_id
                or replay.positions != clean or replay.evidence != evidence or replay.reason != reason):
            _fail('本次处理编号已用于另一项关联，请保留原记录后重新核对')
        return replay, True
    previous = rows[-1] if rows else None
    if expected_previous_digest != (previous.digest if previous else None):
        _fail('原件关联已有新版本，请刷新后重新核对，原历史保留')
    # 一个文件金额位置只属于同一个稳定原工资身份，不能换定位文字或文件登记号重复关联。
    owners = list((await db.scalars(select(LegacyPayrollDocumentCell).where(
        LegacyPayrollDocumentCell.document_digest == document.blob_digest))).all())
    owner_map = {(owner.sheet_index, owner.coordinate): owner for owner in owners}
    existing_links = list((await db.scalars(select(LegacyPayrollDocumentLink).where(
        LegacyPayrollDocumentLink.document_digest == document.blob_digest)
        .execution_options(populate_existing=True))).all())
    for existing in existing_links:
        if not hmac.compare_digest(existing.digest, signed(_values(existing))):
            _fail('原件已有的关联记录无法核对，请联系HR检查，不能重新占用原位置')
        for position in existing.evidence['amount_cells']:
            owner = owner_map.get((position['sheet_index'], position['coordinate']))
            if owner is None or owner.wage_id != existing.wage_id:
                _fail('这个文件的金额位置缺少核对记录，请联系HR检查，不能当成从未关联继续')
    for owner in owners:
        if owner.wage_id != root.id and dict(sheet_index=owner.sheet_index, coordinate=owner.coordinate) in evidence['amount_cells']:
            _fail('这个原文件金额位置已属于另一份原工资，请核对原身份，不能重复关联')
    async with db.begin_nested():
        row = LegacyPayrollDocumentLink(wage_version_id=source.id, wage_id=root.id,
            employee_id=source.employee_id, source_digest=source.digest, document_id=document.id,
            document_digest=document.blob_digest, version=previous.version + 1 if previous else 1,
            previous_id=previous.id if previous else None, previous_digest=previous.digest if previous else None,
            positions=clean, evidence=evidence, request_key=request_key, reason=reason,
            created_by=actor_id, created_at=datetime.now(timezone.utc))
        row.digest = signed(_values(row)); db.add(row); await db.flush()
        for position in evidence['amount_cells']:
            await db.execute(insert(LegacyPayrollDocumentCell).values(document_digest=document.blob_digest,
                **position, wage_id=root.id, first_link_id=row.id).on_conflict_do_nothing())
            owner = await db.get(LegacyPayrollDocumentCell, (document.blob_digest, position['sheet_index'], position['coordinate']), populate_existing=True)
            if owner is None or owner.wage_id != root.id:
                _fail('原件位置已被另一份工资采用，请重新核对；本次关联未保存')
        return row, False


async def external_wage_document_history(db, *, wage_version_id):
    """历史签名与实际原件分开核对；找不到原件不改写旧历史，也不回落为已关联。"""
    if db.new or db.dirty or db.deleted:
        _fail('请先完成本次其他资料保存，再读取原件关联')
    await legacy._lock_read(db)
    root, mapping, source, employee, source_current = await _source(db, wage_version_id)
    rows, output, cache = await _history(db, source), [], {}
    for index, row in enumerate(rows):
        verified, message = False, '原件尚未完整核对，请保留旧记录并联系HR检查。'
        try:
            if row.document_id not in cache:
                cache[row.document_id] = await _document(db, row.document_id)
            document, parsed = cache[row.document_id]
            proof = await run_in_threadpool(_proof, parsed, _positions(row.positions, source), root=root,
                mapping=mapping, source=source, system_number=row.evidence['system_employee_number'], document=document)
            verified = proof == row.evidence and row.document_digest == document.blob_digest
            if verified:
                owners = {(owner.sheet_index, owner.coordinate): owner.wage_id for owner in
                    (await db.scalars(select(LegacyPayrollDocumentCell).where(
                        LegacyPayrollDocumentCell.document_digest == row.document_digest))).all()}
                verified = all(owners.get((position['sheet_index'], position['coordinate'])) == root.id
                    for position in proof['amount_cells'])
            message = '原件、工号、月份和项目位置已逐项核对；原工资记录保留。' if verified else message
        except (LegacyPayrollDocumentLinkError, reader.DocumentReadError):
            message = '原件暂不能与旧关联完整对应，请联系HR补齐原资料；原工资和关联历史保留。'
        current_number = all(anchor['employee_number_kind'] == 'original' or employee.employee_no == row.evidence.get('system_employee_number')
            for anchor in [row.positions['wage'], *row.positions['items']])
        current = bool(verified and source_current and current_number and index == len(rows) - 1)
        if verified and not current:
            message = '原件仍能对应当时的核对记录，但工资来源、工号或关联记录已有更新，请核对当前记录后再使用。'
        output.append(dict(id=row.id, version=row.version, digest=row.digest, previous_digest=row.previous_digest,
            document_id=str(row.document_id), document_digest=row.document_digest, positions=deepcopy(row.positions),
            created_by=row.created_by, created_at=legacy._time(row.created_at), reason=row.reason,
            integrity_verified=verified, current_for_review=current,
            status='LINKED' if current else 'HISTORY' if verified else 'NEEDS_REVIEW', message=message))
    return dict(wage_id=root.id, wage_version_id=source.id, source_digest=source.digest,
        employee_id=source.employee_id, period=source.period, versions=output,
        current_for_review=bool(output and output[-1]['current_for_review']),
        message='已保管原件尚未与本份工资逐项核对；只留存旧文件记录，不表示原件已经找齐并核对。' if not output else output[-1]['message'])


async def external_document_statuses_for_review(db, *, employee_id, year, through_period):
    """按实际当前外部逐月清单回读；不宣称公司尚未提供的其他原资料完整。"""
    if db.new or db.dirty or db.deleted:
        _fail('请先完成本次其他资料保存，再读取原件关联')
    references = await legacy.external_source_references(db, employee_id, year, through_period)
    statuses = []
    for reference in references:
        result = await external_wage_document_history(db, wage_version_id=reference['version_id'])
        current = result['versions'][-1] if result['versions'] else None
        statuses.append(dict(source_reference=deepcopy(reference), period=result['period'],
            current_for_review=result['current_for_review'], link_id=current['id'] if current else None,
            link_digest=current['digest'] if current else None, document_id=current['document_id'] if current else None,
            document_digest=current['document_digest'] if current else None, message=result['message']))
    return dict(employee_id=employee_id, year=year, through_period=through_period, sources=statuses,
        source_count=len(statuses), all_registered_sources_linked=all(row['current_for_review'] for row in statuses),
        proves_full_annual_inventory=False, creates_native_payroll=False)
