"""只读来源确认适配；由后续保存流程先完成授权，再提供实际期初及办理人。

HR表单只提供旧摘要、具体项目ID或明确无年度款及核对说明。
金额、月份、税费和原身份始终取刚重读的实际原工资；本模块不保存确认。
"""
from copy import deepcopy
import json
import re

from sqlalchemy import select

from app.models.system import User
from app.services.annual_opening_native_sources import read_native_opening_wages
from app.services.annual_opening_source_review import (
    HEADER, INVENTORY, OpeningSourceReviewError, normalize_opening_sources,
)

CONFIRMATION_FIELDS = {'detail_id', 'expected_snapshot_digest', 'item_ids', 'no_annual_income', 'reason', 'reference'}


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or value.strip() == '***' or len(value.strip()) > 500:
        raise OpeningSourceReviewError(f'请补齐{label}')
    return value.strip()


def _id(value, label):
    if type(value) is not int or value <= 0:
        raise OpeningSourceReviewError(f'{label}无效，请重新核对')
    return value


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise OpeningSourceReviewError('原资料摘要未读完整，请重新打开核对')
    return value


def _identity_key(value):
    if not isinstance(value, dict) or set(value) != {'system', 'employee_key', 'wage_key'}:
        raise OpeningSourceReviewError('原工资身份映射未读完整，请先核对')
    result = {key: _text(value[key], '原工资身份映射') for key in ('system', 'employee_key', 'wage_key')}
    return json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


async def prepare_native_opening_sources(db, *, employee_id, year, opening, actor_id,
                                         expected_revision, confirmations):
    """同一事务重读native，再构造已核对输入；办理人和opening由受信调用端取得。"""
    _id(actor_id, '本次操作账号')
    _digest(expected_revision)
    if not isinstance(opening, dict) or set(opening) != {'through_period', 'paid_annual', 'pending_deductions'}:
        raise OpeningSourceReviewError('原期初未读完整，请重新打开核对')
    if not isinstance(confirmations, list):
        raise OpeningSourceReviewError('请逐份确认原工资，不能按空资料继续')
    source = await read_native_opening_wages(db, employee_id, year, opening['through_period'])
    if source['revision'] != expected_revision:
        raise OpeningSourceReviewError('原工资清单或资料已经变化，请重新读取核对，本次未采用')
    # 只核对调用端给出的实际账号存在且可用；功能/金额/人员/当前登录授权仍由调用端负责。
    actual_actor = await db.scalar(select(User.id).where(User.id == actor_id,
        User.status == 'active', User.must_change_password.is_(False)))
    if actual_actor is None:
        raise OpeningSourceReviewError('本次操作账号已不可用，请重新登录后核对')
    for wage in source['wages']:
        if wage['issues']:
            raise OpeningSourceReviewError(wage['issues'][0]['message'])
    eligible = {row['detail_id']: row for row in source['wages'] if row['can_select_for_opening']}
    confirmed = {}
    for row in confirmations:
        if not isinstance(row, dict) or set(row) != CONFIRMATION_FIELDS:
            raise OpeningSourceReviewError('只需提交原工资及项目编号、原摘要和核对说明，不能提交金额、月份或办理人身份')
        detail_id = _id(row['detail_id'], '原工资编号')
        if detail_id in confirmed:
            raise OpeningSourceReviewError('同一原工资重复确认，请核对后只保留一份')
        if detail_id not in eligible:
            raise OpeningSourceReviewError('所选工资不属于本次未采用的原工资清单，不能重复或越范围采用')
        if _digest(row['expected_snapshot_digest']) != eligible[detail_id]['native_snapshot_digest']:
            raise OpeningSourceReviewError('这份原工资已变化，请重新读取核对')
        if not isinstance(row['item_ids'], list) or type(row['no_annual_income']) is not bool:
            raise OpeningSourceReviewError('请明确选择原收入项目，或明确确认本单无年度款')
        item_ids = [_id(value, '原收入项目编号') for value in row['item_ids']]
        if len(set(item_ids)) != len(item_ids):
            raise OpeningSourceReviewError('原收入项目重复，请核对后只选择一次')
        wage = eligible[detail_id]
        candidates = set(wage['annual_item_candidate_ids'])
        if row['no_annual_income']:
            if item_ids or not wage['can_confirm_no_annual_income']:
                raise OpeningSourceReviewError('这份工资不能直接确认为无年度款，请先核对原收入细项')
        elif not item_ids or set(item_ids) != candidates:
            raise OpeningSourceReviewError('请完整选择可核对的年度收入原项目（含0元项目）；不能改选其他项目或从前端填金额')
        confirmed[detail_id] = dict(row, item_ids=sorted(item_ids),
            reason=_text(row['reason'], '本次核对说明'), reference=_text(row['reference'], '原资料核对凭据'))
    if set(confirmed) != set(eligible):
        raise OpeningSourceReviewError('原工资尚未逐份确认，不能遗漏无年度款或0元工资来凑合计')
    inventory, wages = [], []
    for detail_id, wage in eligible.items():
        confirmation = confirmed[detail_id]
        original_items = {row['id']: row for row in wage['items']}
        header = {key: deepcopy(wage[key]) for key in HEADER}
        item_keys = [original_items[key]['item_key'] for key in confirmation['item_ids']]
        inventory.append(dict(**header, annual_item_keys=item_keys))
        review = dict(reviewed_by=actor_id, confirmed=True, reference=confirmation['reference'], reason=confirmation['reason'])
        items = [dict(item_id=key, item_key=original_items[key]['item_key'],
            mapping_reference=f'payroll-detail-item:{key}:native-reference', item_type='income',
            purpose='annual_concentrated', basis='pre_tax', amount=original_items[key]['amount'])
            for key in confirmation['item_ids']]
        wages.append(dict(**header, task_id=wage['task_id'], detail_id=detail_id,
            task_status=wage['snapshot']['task']['status'], detail_status=wage['snapshot']['detail']['status'],
            native_snapshot_digest=wage['native_snapshot_digest'],
            mapping_reference=f'payroll-detail:{detail_id}:native-reference', hr_review=review,
            items=items, no_annual_income=confirmation['no_annual_income']))
    return dict(employee_id=employee_id, year=year, opening=deepcopy(opening), actor_id=actor_id,
        native_read_revision=source['revision'], expected_wages=inventory, system_wages=wages,
        native_origins=[dict(original_identity=deepcopy(row['original_identity']),
            detail_id=row['detail_id'], eligible=row['can_select_for_opening'],
            annual_record_ids=[value['id'] for value in row['annual_adoptions']]) for row in source['wages']],
        native_snapshots=[dict(detail_id=row['detail_id'], digest=row['native_snapshot_digest'],
            snapshot=deepcopy(row['snapshot'])) for row in source['wages']], confirmation_saved=False)


def _merge_inventory(rows):
    groups = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != INVENTORY or not isinstance(row['annual_item_keys'], list):
            raise OpeningSourceReviewError('完整原工资及项目清单未读齐，请先核对')
        key = _identity_key(row['original_identity'])
        keys = [_text(value, '原收入项目映射') for value in row['annual_item_keys']]
        if len(keys) != len(set(keys)):
            raise OpeningSourceReviewError('完整清单中同一原收入项目有重复映射')
        groups.setdefault(key, set()).update(keys)
    # 同身份允许不同渠道的正常项目拆分；头部矛盾交给已有标准化规则严格核对。
    return [dict(deepcopy(row), annual_item_keys=sorted(groups[_identity_key(row['original_identity'])])) for row in rows]


def normalize_prepared_opening_sources(*, prepared_native, verified_historical_sources=None):
    """分别核对两类资料后合并；外部bundle只能由受信读取/核对服务提供，不能取HR请求原文。"""
    external = {'expected_wages': [], 'historical_wages': []} if verified_historical_sources is None else verified_historical_sources
    if (not isinstance(external, dict) or set(external) != {'expected_wages', 'historical_wages'}
            or not isinstance(external['expected_wages'], list) or not isinstance(external['historical_wages'], list)):
        raise OpeningSourceReviewError('外部原资料清单未核对完整，不能直接采用请求中的金额或月份')
    native_keys = {_identity_key(row['original_identity']): row for row in prepared_native['native_origins']}
    for row in external['historical_wages']:
        if not isinstance(row, dict):
            raise OpeningSourceReviewError('外部原工资资料未读完整')
        original = row.get('original_identity')
        canonical = _identity_key(original)
        raw = _identity_key(row.get('original_record'))
        if original['system'].strip() == 'hrms-native':
            if canonical not in native_keys or not native_keys[canonical]['eligible']:
                raise OpeningSourceReviewError('外部资料映射到的系统工资已采用或不在本次原工资范围，不能换渠道重复采用')
        if row['original_record']['system'].strip() == 'hrms-native' and raw != canonical:
            raise OpeningSourceReviewError('外部原工资与系统工资的身份映射矛盾，请先核对，不能换身份重复采用')
    inventory = _merge_inventory(prepared_native['expected_wages'] + external['expected_wages'])
    normalized = normalize_opening_sources(prepared_native['employee_id'], prepared_native['year'],
        prepared_native['opening'], inventory, prepared_native['system_wages'], external['historical_wages'])
    return dict(normalized=normalized, native_read_revision=prepared_native['native_read_revision'],
        native_snapshots=deepcopy(prepared_native['native_snapshots']),
        adopted_exclusions=[deepcopy(row) for row in prepared_native['native_origins'] if row['annual_record_ids']],
        historical_sources_supplied=verified_historical_sources is not None,
        confirmation_saved=False)


async def normalize_native_opening_sources(db, *, employee_id, year, opening, actor_id,
                                          expected_revision, confirmations, verified_historical_sources=None):
    prepared = await prepare_native_opening_sources(db, employee_id=employee_id, year=year,
        opening=opening, actor_id=actor_id, expected_revision=expected_revision, confirmations=confirmations)
    return normalize_prepared_opening_sources(prepared_native=prepared,
        verified_historical_sources=verified_historical_sources)
