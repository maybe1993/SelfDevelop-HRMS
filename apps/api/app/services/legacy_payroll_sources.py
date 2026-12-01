"""外部历史工资的独立来源保存和核对读取，不提交事务、不产生系统工资。

这是内部业务契约，不是HTTP权限入口。调用方须先核真实登录、功能、人员范围和
金额许可，并在全部写入等待结束后再复核、统一提交；本模块仅核对实际数据库身份。
"""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json

from sqlalchemy import select, text

from app.models.legacy_payroll import (
    LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion,
)
from app.models.system import Employee, User
from app.services import annual_opening_source_review as rules
from app.services.annual_payment_ledger import signed


LOCK_KEY = 1796140057
MAX_DOCUMENT_BYTES = 64 * 1024 * 1024
MONEY_FIELDS = ('gross_income', 'net_paid', 'annual_income', 'income_tax', 'si_employee', 'hf_employee')


class LegacyPayrollSourceError(ValueError):
    pass


class LegacyPayrollSourceChanged(LegacyPayrollSourceError):
    pass


def _fail(message):
    raise LegacyPayrollSourceError(message)


def _validated(call, *args):
    try:
        return call(*args)
    except rules.OpeningSourceReviewError as exc:
        raise LegacyPayrollSourceError(str(exc)) from None


def _text(value, label, limit=500):
    return _validated(rules._text, value, label, limit)


def _id(value, label):
    return _validated(rules._id, value, label)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _time(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        _fail('外部工资核对时间无法读取，请联系HR检查，原记录保留')
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


async def lock_sources(db):
    """新模块自己的事务闸；不取得原考勤/工资闸，也不提交调用方事务。"""
    await db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': LOCK_KEY})


async def _lock_read(db):
    # 多份查询组成一次核对结果，不能在中间混入另一个版本后按空清单或旧版本继续。
    await db.execute(text('SELECT pg_advisory_xact_lock_shared(:key)'), {'key': LOCK_KEY})


async def _actor(db, actor_id):
    _id(actor_id, '经办账号')
    row = await db.scalar(select(User).where(User.id == actor_id, User.status == 'active')
        .execution_options(populate_existing=True))
    if row is None:
        _fail('经办账号不存在或已停用，请重新核对登录')


def _identity(root):
    return dict(system=root.source_system, employee_key=root.employee_key)


def _mapping_values(root, row):
    return dict(policy='legacy-payroll-employee-v1', original_employee=_identity(root),
        mapping_id=root.id, version=row.version, employee_id=row.employee_id,
        mapping_reference=row.mapping_reference, reason=row.reason, request_key=row.request_key,
        previous_digest=row.previous_digest, created_by=row.created_by, created_at=_time(row.created_at))


def _wage_values(root, mapping, row):
    return dict(policy='legacy-payroll-wage-v1', wage_id=root.id,
        original_record=dict(**_identity(mapping), wage_key=root.wage_key),
        original_identity=root.original_identity, canonical_key=root.canonical_key,
        version=row.version, employee_id=row.employee_id, mapping_version_id=row.mapping_version_id,
        period=row.period, document_key=row.document_key, snapshot=row.snapshot, request_key=row.request_key,
        original_amounts={key: _validated(rules._money, getattr(row, key), '原工资金额') for key in MONEY_FIELDS},
        previous_digest=row.previous_digest, created_by=row.created_by, created_at=_time(row.created_at))


async def _mapping_history(db, root):
    rows = list((await db.scalars(select(LegacyPayrollEmployeeVersion).where(
        LegacyPayrollEmployeeVersion.mapping_id == root.id).order_by(LegacyPayrollEmployeeVersion.version)
        .execution_options(populate_existing=True))).all())
    previous = None
    if not rows:
        _fail('原员工对应关系缺少核对版本，请联系HR检查')
    for number, row in enumerate(rows, 1):
        if (row.version != number or row.previous_digest != previous
                or not hmac.compare_digest(row.digest, signed(_mapping_values(root, row)))):
            _fail('原员工对应历史无法完整核对，请联系HR检查，原记录保留')
        previous = row.digest
    return rows


async def _wage_history(db, root, mapping):
    rows = list((await db.scalars(select(LegacyPayrollWageVersion).where(
        LegacyPayrollWageVersion.wage_id == root.id).order_by(LegacyPayrollWageVersion.version)
        .execution_options(populate_existing=True))).all())
    mappings = {row.id: row for row in await _mapping_history(db, mapping)}
    previous = None
    if not rows or root.canonical_key != _hash(root.original_identity):
        _fail('原工资身份或核对版本无法完整读取，请联系HR检查')
    for number, row in enumerate(rows, 1):
        linked = mappings.get(row.mapping_version_id)
        if (linked is None or linked.employee_id != row.employee_id or row.version != number
                or row.previous_digest != previous or not isinstance(row.snapshot, dict)
                or row.period != row.snapshot.get('period')
                or not hmac.compare_digest(row.digest, signed(_wage_values(root, mapping, row)))):
            _fail('外部原工资历史无法完整核对，请联系HR检查，原记录保留')
        previous = row.digest
    return rows


async def save_employee_mapping(db, *, source_system, employee_key, employee_id,
                                mapping_reference, reason, actor_id, request_key, expected_digest=None):
    """明确更正另存版本；相同请求重试回读原版本，不覆盖历史。"""
    source_system = _text(source_system, '原系统编号', 128)
    employee_key = _text(employee_key, '原员工编号', 128)
    employee_id = _id(employee_id, '本系统员工编号')
    request_key = _text(request_key, '处理编号', 128)
    mapping_reference = _text(mapping_reference, '员工对应核对依据')
    reason = _text(reason, '员工对应核对说明')
    await lock_sources(db)
    await _actor(db, actor_id)
    if await db.get(Employee, employee_id) is None:
        _fail('对应员工不存在，请重新核对原员工身份')
    root = await db.scalar(select(LegacyPayrollEmployee).where(
        LegacyPayrollEmployee.source_system == source_system, LegacyPayrollEmployee.employee_key == employee_key)
        .execution_options(populate_existing=True))
    replay = await db.scalar(select(LegacyPayrollEmployeeVersion).where(
        LegacyPayrollEmployeeVersion.request_key == request_key))
    if replay is not None:
        if (root is None or replay.mapping_id != root.id or replay.employee_id != employee_id
                or replay.mapping_reference != mapping_reference or replay.reason != reason):
            _fail('处理编号已用于另一份员工对应核对，不能改变原内容')
        await _mapping_history(db, root)
        return replay, True
    previous = (await _mapping_history(db, root))[-1] if root is not None else None
    if expected_digest != (previous.digest if previous else None):
        _fail('员工对应关系已变化，请重新读取核对后保存')
    if root is None:
        root = LegacyPayrollEmployee(source_system=source_system, employee_key=employee_key)
        db.add(root)
        await db.flush()
    row = LegacyPayrollEmployeeVersion(mapping_id=root.id, version=previous.version + 1 if previous else 1,
        employee_id=employee_id, mapping_reference=mapping_reference, reason=reason, request_key=request_key,
        previous_digest=previous.digest if previous else None, created_by=actor_id,
        created_at=datetime.now(timezone.utc))
    row.digest = signed(_mapping_values(root, row))
    db.add(row)
    await db.flush()
    return row, False


def document_evidence(content, reference, locator):
    """只保存实际传入文件的摘要及受控引用；文件内容不写进数据库或日志。"""
    if not isinstance(content, bytes) or not content or len(content) > MAX_DOCUMENT_BYTES:
        _fail('原文件须有实际内容且不超过64MB，请先核对资料')
    reference = _text(reference, '原文件受控位置')
    locator = _text(locator, '原文件页码或行定位')
    if len(reference + ' / ' + locator) > 500:
        _fail('原文件位置和页码行定位合计请控制在500字内')
    return dict(digest=hashlib.sha256(content).hexdigest(), reference=reference, locator=locator)


def _snapshot(payload, document, actor_id):
    fields = {'period', 'gross_income', 'net_paid', 'income_items', 'income_tax', 'si_employee',
        'hf_employee', 'tax_reference', 'mapping_reference', 'review_reference', 'reason', 'import_batch', 'no_annual_income'}
    _validated(rules._shape, payload, fields, '外部原工资资料')
    period = _validated(rules._period, payload['period'])
    gross = _validated(rules._money, payload['gross_income'], '原工资税前收入合计')
    net = _validated(rules._money, payload['net_paid'], '原工资实发金额')
    if not isinstance(payload['income_items'], list) or len(payload['income_items']) > 1000:
        _fail('请补齐原收入项目，单份原工资最多1000项')
    items, keys, original_ids = [], set(), set()
    for item in payload['income_items']:
        _validated(rules._shape, item, rules.ITEM | {'original_item_id', 'label'}, '原收入项目')
        if item['item_type'] != 'income' or item['basis'] != 'pre_tax' or item['purpose'] not in {'annual_concentrated', 'regular', 'other'}:
            _fail('请逐项核对原税前收入用途，不能把净付款或扣款当年度收入')
        value = dict(item_key=_text(item['item_key'], '原项目对应编号', 128),
            original_item_id=_text(item['original_item_id'], '原收入项目编号', 128),
            label=_text(item['label'], '原收入项目名称'), mapping_reference=_text(item['mapping_reference'], '原收入项目对应依据'),
            item_type='income', purpose=item['purpose'], basis='pre_tax',
            amount=_validated(rules._money, item['amount'], '原收入项目金额'))
        if value['item_key'] in keys or value['original_item_id'] in original_ids:
            _fail('同一原收入项目重复出现，请核对后只保留一次')
        keys.add(value['item_key']); original_ids.add(value['original_item_id']); items.append(value)
    if sum((Decimal(item['amount']) for item in items), Decimal(0)) != Decimal(gross):
        _fail('原收入项目与税前合计不一致，请补齐明细，不能只用年度合计代替')
    annual = [item for item in items if item['purpose'] == 'annual_concentrated']
    if type(payload['no_annual_income']) is not bool or payload['no_annual_income'] != (not annual):
        _fail('请明确核对本份原工资有无年度款，不能省略项目凑合计')
    tax = {key: _validated(rules._money, payload[key], '原税费或个人缴费')
        for key in ('income_tax', 'si_employee', 'hf_employee')}
    tax['reference'] = _text(payload['tax_reference'], '原税费核对依据')
    tax['digest'] = _hash(dict(**tax, document=document))
    return dict(period=period, original_income=dict(gross_income=gross, net_paid=net,
        items=sorted(items, key=lambda item: item['item_key'])), original_tax=tax, document=deepcopy(document),
        mapping_reference=_text(payload['mapping_reference'], '原工资身份对应依据'),
        import_batch=_text(payload['import_batch'], '迁入批次', 128), no_annual_income=not annual,
        hr_review=dict(reviewed_by=actor_id, confirmed=True,
            reference=_text(payload['review_reference'], 'HR核对凭据'), reason=_text(payload['reason'], 'HR核对说明')))


async def save_external_wage(db, *, mapping_id, mapping_digest, wage_key, payload, document_content,
                             document_reference, locator, actor_id, request_key, expected_digest=None,
                             original_identity=None):
    """一个原工资身份只有一条来源链；重传或改批次不能另建一份已发工资。"""
    mapping_id = _id(mapping_id, '员工对应关系编号')
    wage_key = _text(wage_key, '原工资单编号', 128)
    request_key = _text(request_key, '处理编号', 128)
    document = document_evidence(document_content, document_reference, locator)
    snapshot = _snapshot(payload, document, actor_id)
    await lock_sources(db)
    await _actor(db, actor_id)
    mapping = await db.get(LegacyPayrollEmployee, mapping_id, populate_existing=True)
    if mapping is None:
        _fail('原员工对应关系不存在，请先核对员工')
    links = await _mapping_history(db, mapping)
    head = links[-1]
    if mapping_digest != head.digest:
        _fail('原员工对应关系已变化，请重新核对工资所属员工')
    raw = dict(**_identity(mapping), wage_key=wage_key)
    canonical = _validated(rules._identity, original_identity if original_identity is not None else raw)
    root = await db.scalar(select(LegacyPayrollWage).where(
        LegacyPayrollWage.mapping_id == mapping_id, LegacyPayrollWage.wage_key == wage_key)
        .execution_options(populate_existing=True))
    duplicate = await db.scalar(select(LegacyPayrollWage).where(LegacyPayrollWage.canonical_key == _hash(canonical)))
    if duplicate is not None and (root is None or duplicate.id != root.id):
        _fail('同一原工资已有迁入来源，请读取原记录核对，不能换系统或批次再记一次')
    if root is not None and root.original_identity != canonical:
        _fail('原工资身份不能随更正改变，请先核对原始编号，原历史保留')
    replay = await db.scalar(select(LegacyPayrollWageVersion).where(LegacyPayrollWageVersion.request_key == request_key))
    if replay is not None:
        if root is None or replay.wage_id != root.id or replay.snapshot != snapshot or replay.mapping_version_id != head.id:
            _fail('处理编号已用于另一份原工资核对，不能改变原内容')
        await _wage_history(db, root, mapping)
        return replay, True
    document_key = _hash(dict(digest=document['digest'], locator=document['locator']))
    owners = set((await db.scalars(select(LegacyPayrollWageVersion.wage_id).where(
        LegacyPayrollWageVersion.document_key == document_key))).all())
    if owners and (root is None or owners != {root.id}):
        _fail('同一原文件和行定位已经用于另一份工资，请核对原身份，不能改名后重复迁入')
    previous = (await _wage_history(db, root, mapping))[-1] if root is not None else None
    if expected_digest != (previous.digest if previous else None):
        _fail('原工资已经保存或更正，请重新读取原版本，不能重复迁入或覆盖')
    if root is None:
        root = LegacyPayrollWage(mapping_id=mapping_id, wage_key=wage_key,
            original_identity=canonical, canonical_key=_hash(canonical))
        db.add(root)
        await db.flush()
    row = LegacyPayrollWageVersion(wage_id=root.id, version=previous.version + 1 if previous else 1,
        employee_id=head.employee_id, mapping_version_id=head.id, period=snapshot['period'],
        document_key=document_key, snapshot=snapshot,
        gross_income=Decimal(snapshot['original_income']['gross_income']), net_paid=Decimal(snapshot['original_income']['net_paid']),
        annual_income=sum((Decimal(item['amount']) for item in snapshot['original_income']['items']
            if item['purpose'] == 'annual_concentrated'), Decimal(0)),
        **{key: Decimal(snapshot['original_tax'][key]) for key in ('income_tax', 'si_employee', 'hf_employee')},
        request_key=request_key, previous_digest=previous.digest if previous else None,
        created_by=actor_id, created_at=datetime.now(timezone.utc))
    row.digest = signed(_wage_values(root, mapping, row))
    db.add(row)
    await db.flush()
    return row, False


async def employee_history(db, employee_id, year):
    """返回指定员工自己的历史版本；员工对应更正后不泄露新员工的版本内容。"""
    _id(employee_id, '员工编号')
    if type(year) is not int or not 1900 <= year <= 9998:
        _fail('请选择有效的所属年度')
    await _lock_read(db)
    if await db.scalar(select(Employee.id).where(Employee.id == employee_id)) is None:
        _fail('员工不存在，请重新核对原工资所属员工')
    mapping_ids = select(LegacyPayrollEmployeeVersion.mapping_id).where(LegacyPayrollEmployeeVersion.employee_id == employee_id)
    roots = list((await db.scalars(select(LegacyPayrollEmployee).where(LegacyPayrollEmployee.id.in_(mapping_ids))
        .order_by(LegacyPayrollEmployee.id).execution_options(populate_existing=True))).all())
    mappings, wages = [], []
    for mapping in roots:
        links = await _mapping_history(db, mapping)
        own_links = [row for row in links if row.employee_id == employee_id]
        mappings.append(dict(mapping_id=mapping.id, **_identity(mapping), current_for_employee=links[-1].employee_id == employee_id,
            versions=[dict(id=row.id, **_mapping_values(mapping, row), digest=row.digest,
                is_latest=row.id == links[-1].id) for row in own_links]))
        records = list((await db.scalars(select(LegacyPayrollWage).where(LegacyPayrollWage.mapping_id == mapping.id)
            .order_by(LegacyPayrollWage.id).execution_options(populate_existing=True))).all())
        for root in records:
            rows = await _wage_history(db, root, mapping)
            for row in rows:
                if row.employee_id != employee_id or not row.period.startswith(f'{year}-'):
                    continue
                current = row.id == rows[-1].id and row.mapping_version_id == links[-1].id
                wages.append(dict(id=row.id, wage_id=root.id, version=row.version, employee_id=employee_id,
                    mapping_version_id=row.mapping_version_id, period=row.period, snapshot=deepcopy(row.snapshot),
                    original_record=dict(**_identity(mapping), wage_key=root.wage_key),
                    original_identity=deepcopy(root.original_identity), request_key=row.request_key,
                    previous_digest=row.previous_digest, digest=row.digest, created_by=row.created_by,
                    created_at=_time(row.created_at), current_for_review=current,
                    message='已保存外部原工资核对版本，不是本系统已锁定工资。' if current else
                        '保留原核对历史；员工对应或原工资已有新版本，本版不再作为当前来源。'))
    return dict(employee_id=employee_id, year=year, mappings=mappings, wages=wages,
        kind='historical_import', creates_native_payroll=False)


def _window(employee_id, year, through_period):
    _id(employee_id, '员工编号')
    through = _validated(rules._period, through_period)
    if (type(year) is not int or not 1900 <= year <= 9998
            or through[:4] != str(year) and through != f'{year - 1}-12'):
        _fail('请按本年实际接续月份核对外部原工资')
    return through


async def _current_versions_for_review(db, employee_id, year, through_period):
    through = _window(employee_id, year, through_period)
    await _lock_read(db)
    if await db.scalar(select(Employee.id).where(Employee.id == employee_id)) is None:
        _fail('员工不存在，请重新核对原工资所属员工')
    mapping_ids = select(LegacyPayrollEmployeeVersion.mapping_id).where(LegacyPayrollEmployeeVersion.employee_id == employee_id)
    mappings = list((await db.scalars(select(LegacyPayrollEmployee).where(
        LegacyPayrollEmployee.id.in_(mapping_ids)).order_by(LegacyPayrollEmployee.id)
        .execution_options(populate_existing=True))).all())
    selected = []
    for mapping in mappings:
        current_mapping = (await _mapping_history(db, mapping))[-1]
        roots = list((await db.scalars(select(LegacyPayrollWage).where(
            LegacyPayrollWage.mapping_id == mapping.id).order_by(LegacyPayrollWage.id)
            .execution_options(populate_existing=True))).all())
        for root in roots:
            latest = (await _wage_history(db, root, mapping))[-1]
            if not latest.period.startswith(f'{year}-') or latest.period > through:
                continue
            if employee_id not in (latest.employee_id, current_mapping.employee_id):
                continue
            if latest.mapping_version_id != current_mapping.id:
                raise LegacyPayrollSourceChanged('原员工对应关系已有新版本，请逐份重新核对外部工资，不能按空清单继续')
            if latest.employee_id == employee_id:
                selected.append((root, mapping, latest, current_mapping))
    return selected


def _export_row(root, mapping, row):
    snapshot = row.snapshot
    annual = [item for item in snapshot['original_income']['items'] if item['purpose'] == 'annual_concentrated']
    raw = dict(**_identity(mapping), wage_key=root.wage_key)
    original = dict(original_record=raw, period=row.period,
        original_income=snapshot['original_income'], original_tax=snapshot['original_tax'])
    return dict(employee_id=row.employee_id, period=row.period, original_identity=deepcopy(root.original_identity),
        original_wage_digest=_hash(original), original_tax=deepcopy(snapshot['original_tax']),
        mapping_reference=snapshot['mapping_reference'], hr_review=deepcopy(snapshot['hr_review']),
        items=[{key: deepcopy(value) for key, value in item.items() if key != 'label'} for item in annual],
        no_annual_income=snapshot['no_annual_income'], original_record=raw,
        document_digest=snapshot['document']['digest'], locator=snapshot['document']['reference'] + ' / ' + snapshot['document']['locator'],
        import_batch=snapshot['import_batch'])


def _bundle(rows):
    return dict(expected_wages=[{**{key: deepcopy(row[key]) for key in rules.HEADER},
        'annual_item_keys': sorted(item['item_key'] for item in row['items'])} for row in rows], historical_wages=rows)


def _reference(row, mapping_version):
    return dict(wage_id=row.wage_id, version_id=row.id, digest=row.digest,
        mapping_version_id=mapping_version.id, mapping_digest=mapping_version.digest)


async def historical_wages_for_review(db, employee_id, year, through_period):
    """从已核对最新版本生成纯来源规则所需结构；不能代替完整原工资清单。"""
    selected = await _current_versions_for_review(db, employee_id, year, through_period)
    return [_export_row(root, mapping, row) for root, mapping, row, _ in selected]


async def verified_historical_sources(db, employee_id, year, through_period):
    """提供给系统内适配器的两字段bundle；不包含虚构的系统工资状态或明细ID。

    expected_wages是本库已迁入、已核对的外部来源清单，不能证明尚未提供的原始资料完整。
    调用方仍须与系统内完整工资清单、原期初合计共同核对，不能单靠本函数判定缺资料为0。
    """
    rows = await historical_wages_for_review(db, employee_id, year, through_period)
    return _bundle(rows)


async def external_source_references(db, employee_id, year, through_period):
    """供核对存储签入的当前完整引用；不把调用方提交的已核对声明当成来源。"""
    selected = await _current_versions_for_review(db, employee_id, year, through_period)
    return [_reference(row, mapping_version) for _, _, row, mapping_version in selected]


async def historical_sources_by_reference(db, employee_id, year, through_period, references, *, require_current=False):
    """回读并验证0058保存的明确来源版本，返回(bundle, 当前仍完整且未变)。"""
    through = _window(employee_id, year, through_period)
    if type(require_current) is not bool or not isinstance(references, list) or len(references) > 1000:
        _fail('外部原工资版本引用未读完整，请联系HR核对')
    await _lock_read(db)
    seen, rows = set(), []
    for ref in references:
        _validated(rules._shape, ref, {'wage_id', 'version_id', 'digest', 'mapping_version_id', 'mapping_digest'}, '外部原工资版本引用')
        for key in ('wage_id', 'version_id', 'mapping_version_id'):
            _id(ref[key], '原工资版本编号')
        for key in ('digest', 'mapping_digest'):
            _validated(rules._digest, ref[key], '原工资版本摘要')
        if ref['wage_id'] in seen:
            _fail('同一原工资版本重复引用，请核对后只保留一次')
        seen.add(ref['wage_id'])
        root = await db.get(LegacyPayrollWage, ref['wage_id'], populate_existing=True)
        if root is None:
            _fail('引用的原工资来源不存在，请保留原核对记录并联系HR检查')
        mapping = await db.get(LegacyPayrollEmployee, root.mapping_id, populate_existing=True)
        if mapping is None:
            _fail('引用的原员工对应关系无法读取，请联系HR核对')
        versions = await _wage_history(db, root, mapping)
        row = next((item for item in versions if item.id == ref['version_id']), None)
        mapping_version = next((item for item in await _mapping_history(db, mapping)
            if item.id == ref['mapping_version_id']), None)
        if (row is None or mapping_version is None or row.employee_id != employee_id
                or not row.period.startswith(f'{year}-') or row.period > through
                or row.mapping_version_id != mapping_version.id or ref != _reference(row, mapping_version)):
            _fail('原工资的员工、月份或版本摘要与引用不一致，请联系HR核对')
        rows.append(_export_row(root, mapping, row))
    try:
        current_refs = await external_source_references(db, employee_id, year, through)
        current = sorted(references, key=lambda ref: ref['wage_id']) == sorted(current_refs, key=lambda ref: ref['wage_id'])
    except LegacyPayrollSourceChanged:
        current = False
    if require_current and not current:
        raise LegacyPayrollSourceChanged('外部原工资清单或版本已变化，请重新读取完整来源后核对')
    return _bundle(rows), current
