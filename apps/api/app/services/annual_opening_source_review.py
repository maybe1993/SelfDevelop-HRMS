"""旧年度期初的来源结构与金额核对；只用调用方实际回读/核验的快照，不读写数据库。

摘要不是认证签名。本模块不能证明传入ID、锁定状态、映射或HR身份真实；
后续适配器必须核对原记录。这里不生成收入、年度采用、收款或退款。
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re


POLICY = 'annual-opening-source-review-v1'
HEADER = {'employee_id', 'period', 'original_identity', 'original_wage_digest', 'original_tax'}
INVENTORY = HEADER | {'annual_item_keys'}
COMMON = HEADER | {'mapping_reference', 'hr_review', 'items', 'no_annual_income'}
SYSTEM = {'task_id', 'detail_id', 'task_status', 'detail_status', 'native_snapshot_digest'}
HISTORICAL = {'original_record', 'document_digest', 'locator', 'import_batch'}
ITEM = {'item_key', 'mapping_reference', 'item_type', 'purpose', 'basis', 'amount'}
MAX_MONEY = Decimal('999999999999.99')


class OpeningSourceReviewError(ValueError):
    """资料不足或互相矛盾，调用方应提示待核对，不采用默认0。"""


def _error(message):
    raise OpeningSourceReviewError(message)


def _shape(value, fields, label):
    if not isinstance(value, dict) or set(value) != fields:
        _error(f'{label}未读完整，请先核对原资料')


def _text(value, label, maximum=500):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        _error(f'请补齐{label}，本次资料待核对')
    return value.strip()


def _id(value, label):
    if type(value) is not int or value <= 0:
        _error(f'{label}无效，请先核对原记录')
    return value


def _money(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        _error(f'{label}须按原记录核对到分，不能使用浮点金额')
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or amount > MAX_MONEY or amount != amount.quantize(Decimal('.01')):
            raise ValueError()
    except (ValueError, TypeError, InvalidOperation):
        _error(f'{label}须是核对到分的非负金额')
    return format(amount, '.2f')


def _period(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:19|[2-9]\d)\d{2}-(?:0[1-9]|1[0-2])', value) or int(value[:4]) > 9998:
        _error('请补齐原工资的实际年月，本次资料待核对')
    return value


def _digest(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        _error(f'请补齐{label}，本次资料待核对')
    return value


def _json(value):
    if value is None or isinstance(value, (str, bool)) or type(value) is int:
        return value
    if isinstance(value, list):
        return [_json(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json(item) for key, item in value.items()}
    _error('原期初内容无法完整读取，请核对后再补来源')


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def _identity(value):
    _shape(value, {'system', 'employee_key', 'wage_key'}, '原工资身份')
    return {key: _text(value[key], '原系统、原员工和原工资编号', 128)
            for key in ('system', 'employee_key', 'wage_key')}


def _tax(value):
    _shape(value, {'income_tax', 'si_employee', 'hf_employee', 'reference', 'digest'}, '原税费依据')
    return dict(income_tax=_money(value['income_tax'], '原个税'),
                si_employee=_money(value['si_employee'], '原个人社保'),
                hf_employee=_money(value['hf_employee'], '原个人公积金'),
                reference=_text(value['reference'], '原税费核对凭据'),
                digest=_digest(value['digest'], '原税费摘要'))


def _header(row, employee_id, year, through):
    if row['employee_id'] != employee_id or type(row['employee_id']) is not int:
        _error('原工资的员工关联不一致，请核对映射')
    period = _period(row['period'])
    if int(period[:4]) != year or period > through:
        _error('原工资月份不属于本年接续范围，不能混入其他年度或较晚月份')
    return dict(employee_id=employee_id, period=period, original_identity=_identity(row['original_identity']),
                original_wage_digest=_digest(row['original_wage_digest'], '原工资摘要'),
                original_tax=_tax(row['original_tax']))


def _review(value):
    _shape(value, {'reviewed_by', 'confirmed', 'reference', 'reason'}, 'HR核对记录')
    if value['confirmed'] is not True:
        _error('原资料尚未明确核对，不能采用年度款来源')
    return dict(reviewed_by=_id(value['reviewed_by'], '办理人账号编号'), confirmed=True,
                reference=_text(value['reference'], 'HR核对凭据'), reason=_text(value['reason'], 'HR核对说明'))


def _opening(value, year):
    _shape(value, {'through_period', 'paid_annual', 'pending_deductions'}, '原期初')
    through = _period(value['through_period'])
    if int(through[:4]) != year and through != f'{year - 1}-12':
        _error('接续月份应为本年或上年12月')
    paid = _money(value['paid_annual'], '原期初本年已发年度款')
    if through == f'{year - 1}-12' and Decimal(paid) > 0:
        _error('接续到上年12月时，本年已发年度款请填写0；上年的待扣款仍可保留。')
    if not isinstance(value['pending_deductions'], list):
        _error('原期初待扣明细未读完整，不能借补来源改变余额')
    return dict(through_period=through, paid_annual=paid, pending_deductions=_json(value['pending_deductions']))


def _channel(row, kind):
    base = dict(kind=kind, mapping_reference=_text(row['mapping_reference'], '原工资身份映射依据'),
                hr_review=_review(row['hr_review']))
    if kind == 'system_wage':
        if row['task_status'] != 'locked' or row['detail_status'] not in ('locked', 'adjusted'):
            _error('系统内原工资尚未锁定或状态不明，不能作为已发来源')
        return {**base, 'task_id': _id(row['task_id'], '原工资任务编号'),
                'detail_id': _id(row['detail_id'], '原工资明细编号'),
                'task_status': 'locked', 'detail_status': row['detail_status'],
                'native_snapshot_digest': _digest(row['native_snapshot_digest'], '系统原工资快照摘要')}
    return {**base, 'original_record': _identity(row['original_record']),
            'document_digest': _digest(row['document_digest'], '外部原文件摘要'),
            'locator': _text(row['locator'], '原文件及行定位'),
            'import_batch': _text(row['import_batch'], '历史迁入批次', 128)}


def _item(row, kind):
    _shape(row, ITEM | ({'item_id'} if kind == 'system_wage' else {'original_item_id'}), '原年度收入项目')
    if row['item_type'] != 'income' or row['purpose'] != 'annual_concentrated' or row['basis'] != 'pre_tax':
        _error('年度款须采用明确的原税前收入项目，不能用实发净额、扣款或混合未拆清项目代替')
    result = dict(item_key=_text(row['item_key'], '原收入项目映射编号', 128),
                  mapping_reference=_text(row['mapping_reference'], '原收入项目映射依据'),
                  item_type='income', purpose='annual_concentrated', basis='pre_tax',
                  amount=_money(row['amount'], '原年度收入金额'))
    if kind == 'system_wage':
        result['item_id'] = _id(row['item_id'], '原收入明细编号')
    else:
        result['original_item_id'] = _text(row['original_item_id'], '外部原收入项目编号', 128)
    return result


def normalize_opening_sources(employee_id, year, opening, expected_wages, system_wages, historical_wages):
    """核对完整工资清单与分项快照；返回新对象，原期初及输入资料不改。

    expected_wages须由未来适配器取得完整清单；两类快照都须先核验身份与映射。
    稳定月ID不含批次/type/版本；月摘要核对原财政内容，revision保留全部核对证据。
    """
    _id(employee_id, '员工编号')
    if type(year) is not int or not 1900 <= year <= 9998:
        _error('请选择有效的所属年度')
    anchor = _opening(opening, year)
    if not all(isinstance(rows, list) for rows in (expected_wages, system_wages, historical_wages)):
        _error('请补齐完整原工资清单和两类来源资料，不能按空清单或0继续')
    expected = {}
    for row in expected_wages:
        _shape(row, INVENTORY, '完整原工资清单')
        value = _header(row, employee_id, year, anchor['through_period'])
        if not isinstance(row['annual_item_keys'], list):
            _error('请补齐每份原工资已核对的年度收入项目清单')
        item_keys = [_text(item, '原年度收入项目清单', 128) for item in row['annual_item_keys']]
        if len(item_keys) != len(set(item_keys)):
            _error('原年度收入项目清单有重复身份，请先核对')
        value['annual_item_keys'] = sorted(item_keys)
        key = _encoded(value['original_identity'])
        if key in expected and expected[key] != value:
            _error('同一原工资清单出现不同摘要或项目，请先核对映射')
        expected[key] = value
    grouped = {}
    native_details = {}; raw_wages = {}; raw_items = set()
    for kind, rows, extra in (('system_wage', system_wages, SYSTEM), ('historical_import', historical_wages, HISTORICAL)):
        for row in rows:
            _shape(row, COMMON | extra, '系统工资资料' if kind == 'system_wage' else '历史迁入资料')
            header = _header(row, employee_id, year, anchor['through_period'])
            key = _encoded(header['original_identity'])
            if key not in expected or header != {name: expected[key][name] for name in HEADER}:
                _error('原员工、月份、税费或工资摘要与完整清单不一致，请先核对')
            if type(row['no_annual_income']) is not bool or not isinstance(row['items'], list):
                _error('请明确核对本份工资有无年度款及其原项目')
            if row['no_annual_income'] != (len(row['items']) == 0):
                _error('无年度款声明与原收入明细矛盾，不能省略工资项目凑合计')
            if row['no_annual_income'] != (len(expected[key]['annual_item_keys']) == 0):
                _error('有无年度款与完整原工资核对清单不一致，请先核对')
            channel = _channel(row, kind)
            channel['channel_id'] = _hash(channel)
            if kind == 'system_wage':
                local = row['detail_id']
                original = (key, row['task_id'], row['detail_status'], row['native_snapshot_digest'])
                if local in native_details and native_details[local] != original:
                    _error('同一系统工资明细出现不同身份或快照，请先核对')
                native_details[local] = original
            else:
                raw = _encoded(channel['original_record'])
                if raw in raw_wages and raw_wages[raw] != key:
                    _error('同一外部原工资映射到不同身份，不能因更换批次重复采用')
                raw_wages[raw] = key
            group = grouped.setdefault(key, dict(**header, no_annual_income=row['no_annual_income'], items={}, channels={}))
            if group['no_annual_income'] != row['no_annual_income']:
                _error('同一原工资的年度款声明互相矛盾，请先核对')
            group['channels'][_encoded(channel)] = channel
            for raw_item in row['items']:
                item = _item(raw_item, kind)
                if item['item_key'] not in expected[key]['annual_item_keys']:
                    _error('年度收入项目不在原工资已核对清单内，不能改用其他项目凑金额')
                local_item = ('system', item['item_id']) if kind == 'system_wage' else (
                    'historical', _encoded(channel['original_record']), item['original_item_id'])
                if item['item_key'] in group['items'] or local_item in raw_items:
                    _error('同一原收入项目重复出现或映射冲突，请核对后只保留一份，不能再次累计')
                raw_items.add(local_item)
                group['items'][item['item_key']] = dict(**item, kind=kind,
                    channel_id=channel['channel_id'], wage_mapping_reference=channel['mapping_reference'],
                    hr_review=deepcopy(channel['hr_review']))
    if set(grouped) != set(expected):
        _error('有原工资尚未核对年度款，不能省略工资单凑成0或合计')
    wages = []; months = {}
    for key, group in sorted(grouped.items()):
        if set(group['items']) != set(expected[key]['annual_item_keys']):
            _error('原工资年度收入项目尚未全部核对，不能省略项目凑合计')
        items = [group['items'][name] for name in sorted(group['items'])]
        amount = sum((Decimal(item['amount']) for item in items), Decimal(0))
        normalized = {**{name: deepcopy(group[name]) for name in HEADER},
            'wage_id': 'legacy-wage:' + _hash(group['original_identity']),
            'no_annual_income': group['no_annual_income'], 'items': items,
            'channels': [group['channels'][name] for name in sorted(group['channels'])],
            'amount': format(amount, '.2f')}
        fiscal = {name: deepcopy(normalized[name]) for name in HEADER | {'wage_id', 'no_annual_income', 'amount'}}
        fiscal['items'] = [{name: item[name] for name in ('item_key', 'item_type', 'purpose', 'basis', 'amount')} for item in items]
        normalized['source_revision'] = _hash(fiscal)
        wages.append(normalized)
        months.setdefault(group['period'], []).append(normalized)
    monthly = []
    for period, rows in sorted(months.items()):
        values = sorted(rows, key=lambda row: row['wage_id'])
        amount = sum((Decimal(row['amount']) for row in values), Decimal(0))
        month = dict(source_id=f'legacy-opening:{employee_id}:{period}', period=period,
                     amount=format(amount, '.2f'), wage_ids=[row['wage_id'] for row in values])
        month['source_revision'] = _hash(dict(employee_id=employee_id, year=year, **month,
            wages=[dict(wage_id=row['wage_id'], source_revision=row['source_revision']) for row in values]))
        monthly.append(month)
    total = sum((Decimal(row['amount']) for row in monthly), Decimal(0))
    if total != Decimal(anchor['paid_annual']):
        _error('逐月原年度款与期初本年已发合计不一致，请补齐来源，不能生成月份或按0采用')
    result = dict(policy=POLICY, status='CHECKED', employee_id=employee_id, year=year,
        opening_anchor=anchor, opening_digest=_hash(dict(employee_id=employee_id, year=year, opening=anchor)),
        expected_wage_count=len(expected), wages=wages, months=monthly, paid_annual=format(total, '.2f'))
    result['revision'] = _hash(result)
    return result
