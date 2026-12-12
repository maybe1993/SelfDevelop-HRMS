"""旧年度期初逐月来源的内部追加存储及历史核验。

不提供HTTP入口，不以HR自报的CHECKED/confirmed/金额作可信来源。
prepare在同一事务实际重读两类来源，append只接本事务封装；均不commit。
调用方仍须核对真实登录、薪资维护/原工资读取、金额许可及完整员工范围，
且在最终提交前复核当前登录。历史读取不占0057独占写闸，不自动选择/启用记录。
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re

from sqlalchemy import select

from app.models.annual_opening_review import AnnualOpeningReview
from app.models.annual_payment import AnnualPaymentPlan
from app.models.system import Employee, User
from app.services.annual_payment_ledger import signed
from app.services.annual_opening_source_review import (
    HEADER, ITEM, SYSTEM, HISTORICAL,
    _opening, normalize_opening_sources,
)

POLICY = 'annual-opening-review-store-v1'
_PACKET = {'policy', 'employee_id', 'year', 'plan_id', 'plan_digest', 'actor_id',
           'normalized', 'native_read_revision', 'native_snapshots', 'adopted_exclusions',
           'external_source_references'}
_KEY = object()


class OpeningReviewStoreError(ValueError):
    pass


def _error(message='逐月来源核对历史无法完整核对，请联系HR检查'):
    raise OpeningReviewStoreError(message)


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def _id(value):
    if type(value) is not int or value <= 0:
        _error('员工、计划或办理人编号无效，请重新打开核对')
    return value


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or value.strip() == '***' or len(value.strip()) > limit:
        _error('请补齐请求编号和本次核对原因')
    return value.strip()


def _valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _plan_values(row):
    return dict(employee_id=row.employee_id, year=row.year, version=row.version,
        month_ratios=row.month_ratios, salary_profiles=row.salary_profiles, reason=row.reason,
        created_by=row.created_by, opening_balance=row.opening_balance,
        **({'prior_reviews': row.prior_reviews} if getattr(row, 'prior_reviews', None) is not None else {}))


async def _plans(db, employee_id, year):
    rows = list((await db.scalars(select(AnnualPaymentPlan).where(
        AnnualPaymentPlan.employee_id == employee_id, AnnualPaymentPlan.year == year)
        .order_by(AnnualPaymentPlan.version).execution_options(populate_existing=True))).all())
    for version, row in enumerate(rows, 1):
        values = _plan_values(row)
        legacy = {key: value for key, value in values.items() if key != 'opening_balance'}
        if (row.version != version or not _valid_digest(row.digest) or not (
                hmac.compare_digest(row.digest, signed(values)) or
                row.opening_balance is None and hmac.compare_digest(row.digest, signed(legacy)))):
            _error('原年度计划无法完整核对，请联系HR检查；原记录未改')
    return {row.id: row for row in rows}


def _check_normalized(value):
    """从保存的分项/渠道完整重建，不能只相信状态名、合计或可自行重算的SHA。"""
    try:
        expected, native, historical = [], [], []
        for wage in value['wages']:
            header = {key: deepcopy(wage[key]) for key in HEADER}
            expected.append(dict(**header, annual_item_keys=[item['item_key'] for item in wage['items']]))
            for channel in wage['channels']:
                kind = channel['kind']
                if kind not in ('system_wage', 'historical_import'):
                    _error()
                keys = ITEM | ({'item_id'} if kind == 'system_wage' else {'original_item_id'})
                items = [{key: deepcopy(item[key]) for key in keys} for item in wage['items']
                         if item['channel_id'] == channel['channel_id']]
                extra = SYSTEM if kind == 'system_wage' else HISTORICAL
                source = dict(**header, mapping_reference=channel['mapping_reference'],
                    hr_review=deepcopy(channel['hr_review']), no_annual_income=wage['no_annual_income'],
                    items=items, **{key: deepcopy(channel[key]) for key in extra})
                (native if kind == 'system_wage' else historical).append(source)
        rebuilt = normalize_opening_sources(value['employee_id'], value['year'], value['opening_anchor'], expected, native, historical)
        if rebuilt != value:
            _error()
    except (KeyError, TypeError, ValueError, ArithmeticError):
        _error()


def awaiting_uploaders(row):
    adoption = row.sources.get('adoption') or {}
    return bool(adoption.get('owners') and
        set(adoption['confirmed']) != {entry['user_id'] for entry in adoption['owners']})


def carried_confirmations(previous, plan_digest, revision, choice):
    """仅承接尚未齐签且依据完全相同的上一轮。已齐签后再确认，另起一轮。"""
    if not previous or not awaiting_uploaders(previous):
        return set()
    before = previous.sources['adoption']
    if (previous.plan_digest != plan_digest or previous.sources['native_read_revision'] != revision
            or before['links'] != choice['links'] or before['owners'] != choice['owners']):
        return set()
    return set(before['confirmed'])


def _check_signatures(value, prior):
    # 每条原表必须关联到确切上传人。每次只能在原有确认人中增加当前操作人。
    approval = value.get('adoption') or {}
    if 'owners' not in approval:
        return
    owners = {_id(x['user_id']) for x in approval['owners']}
    actor = value['actor_id']
    before = carried_confirmations(prior, value['plan_digest'], value['native_read_revision'], approval)
    if (len(owners) < 2 or actor not in owners or actor in before
            or [_id(x['version_id']) for x in approval['owners']] != [x['version_id'] for x in approval['links']]
            or approval['confirmed'] != sorted(before | {actor})):
        _error()


def _used_months(months):
    return [m for m in months if m['source'] == 'external']


def _check_packet(value):
    try:
        if not isinstance(value, dict) or set(value) not in (_PACKET, _PACKET | {'adoption'}) or value['policy'] != POLICY:
            _error()
        if 'adoption' in value and (not isinstance(value['adoption'], dict)
                or set(value['adoption']) not in ({'links', 'months'}, {'links', 'months', 'owners', 'confirmed'})):
            _error()
        normalized = value['normalized']
        _check_normalized(normalized)
        if (normalized['employee_id'] != value['employee_id'] or normalized['year'] != value['year']
                or not _valid_digest(value['plan_digest']) or not _valid_digest(value['native_read_revision'])
                or not isinstance(value['native_snapshots'], list) or not isinstance(value['adopted_exclusions'], list)
                or not isinstance(value['external_source_references'], list)):
            _error()
        snapshots = {}
        for row in value['native_snapshots']:
            if not isinstance(row, dict) or set(row) != {'detail_id', 'digest', 'snapshot'}:
                _error()
            detail = row['snapshot']['detail']
            task = row['snapshot']['task']
            if (row['detail_id'] in snapshots or row['detail_id'] != detail['id']
                    or detail['employee_id'] != value['employee_id'] or not task or detail['task_id'] != task['id']
                    or not _valid_digest(row['digest']) or row['digest'] != _hash(row['snapshot'])):
                _error()
            snapshots[row['detail_id']] = row
        for wage in normalized['wages']:
            for channel in wage['channels']:
                if channel['kind'] == 'system_wage':
                    original = snapshots[channel['detail_id']]
                    if (original['digest'] != channel['native_snapshot_digest']
                            or original['snapshot']['detail']['period'] != wage['period']
                            or original['snapshot']['task']['id'] != channel['task_id']):
                        _error()
        refs = set()
        for ref in value['external_source_references']:
            if not isinstance(ref, dict) or set(ref) != {'wage_id', 'version_id', 'digest', 'mapping_version_id', 'mapping_digest'}:
                _error()
            for key in ('wage_id', 'version_id', 'mapping_version_id'):
                _id(ref[key])
            if ref['wage_id'] in refs or not _valid_digest(ref['digest']) or not _valid_digest(ref['mapping_digest']):
                _error()
            refs.add(ref['wage_id'])
    except (KeyError, TypeError, ValueError, ArithmeticError):
        _error()


class PreparedOpeningReview:
    """仅供内部同事务交接；不提供从请求JSON构造的方法。"""
    __slots__ = ('_raw', '_seal', '_session', '_transaction', '_nested')

    def __init__(self, key, raw, session, transaction, nested):
        if key is not _KEY:
            _error('来源须由系统实际回读核对，不能直接提交已核对清单')
        self._raw, self._session, self._transaction, self._nested = raw, session, transaction, nested
        self._seal = signed(dict(policy=POLICY, prepared=raw))


def _unpack(db, prepared):
    if (type(prepared) is not PreparedOpeningReview or prepared._session is not db.sync_session
            or prepared._transaction is not db.sync_session.get_transaction()
            or prepared._nested is not db.sync_session.get_nested_transaction()
            or not hmac.compare_digest(prepared._seal, signed(dict(policy=POLICY, prepared=prepared._raw)))):
        _error('来源须在本次事务实际回读核对，不能直接采用外部清单或旧确认')
    value = json.loads(prepared._raw)
    _check_packet(value)
    return value


async def prepare_review_sources(db, *, plan_id, actor_id, expected_native_revision, confirmations, expected_external_references, adopt_for_payroll=False):
    """唯一公开准备入口：只接原计划/原工资引用及说明，不接金额/已核对状态。

    顺序固定：0057来源写闸→员工→办理人User→回读来源。持有到外层提交/回滚。
    先锁User再INSERT，避免同办理人不同员工的User外键锁升级互等。
    """
    from app.services.legacy_payroll_sources import (
        lock_sources, historical_sources_by_reference,
    )
    from app.services.annual_opening_source_adapter import (
        prepare_native_opening_sources, normalize_prepared_opening_sources,
    )
    _id(plan_id); _id(actor_id)
    if db.new or db.dirty or db.deleted:
        _error('请先完成当前资料修改，再核对逐月来源；本次未保存或丢弃修改')
    await lock_sources(db)
    original = await db.get(AnnualPaymentPlan, plan_id, populate_existing=True)
    if original is None:
        _error('原计划不存在或无权处理')
    if await db.scalar(select(Employee.id).where(Employee.id == original.employee_id).with_for_update()) is None:
        _error('员工不存在或无权处理')
    actor = await db.scalar(select(User).where(User.id == actor_id).with_for_update().execution_options(populate_existing=True))
    if actor is None or actor.status != 'active' or actor.must_change_password:
        _error('本次操作账号已不可用，请重新登录')
    plans = await _plans(db, original.employee_id, original.year)
    original = plans[plan_id]
    if original.opening_balance is None:
        _error('原计划没有期初资料，不需要补逐月来源')
    native = await prepare_native_opening_sources(db, employee_id=original.employee_id, year=original.year,
        opening=original.opening_balance, actor_id=actor_id, expected_revision=expected_native_revision, confirmations=confirmations)
    refs = deepcopy(expected_external_references)
    external, current = await historical_sources_by_reference(db, original.employee_id, original.year,
        original.opening_balance['through_period'], refs, require_current=True)
    if current is not True:
        _error('外部原工资来源已变化，请重新打开核对')
    if adopt_for_payroll:
        from app.services.annual_opening_adoption import choose
        choice = await choose(db, {w['snapshot']['detail']['period'] for w in native['native_snapshots']}, refs, external)
        if choice['pending']:
            _error('请先核对缺少系统工资月份的原件。')
        if choice['uploaders'] and actor_id not in choice['uploaders']:
            _error('只有上传本次所用原表的薪资专员才能确认。请核对原表的上传人。')
        external = choice['bundle']
        if not native['system_wages'] and not external['historical_wages']:
            _error('请先补齐原工资，不能按零确认。')
    refs.sort(key=lambda ref: ref['wage_id'])
    merged = normalize_prepared_opening_sources(prepared_native=native, verified_historical_sources=external)
    if merged['historical_sources_supplied'] is not True or merged['confirmation_saved'] is not False:
        _error()
    value = dict(policy=POLICY, employee_id=original.employee_id, year=original.year,
        plan_id=original.id, plan_digest=original.digest, actor_id=actor_id,
        normalized=merged['normalized'], native_read_revision=merged['native_read_revision'],
        native_snapshots=merged['native_snapshots'], adopted_exclusions=merged['adopted_exclusions'],
        external_source_references=refs)
    if adopt_for_payroll:
        value['adoption'] = dict(links=choice['links'], months=choice['months'])
        if len(choice['uploaders']) > 1:
            rows = await review_history(db, original.employee_id, original.year)
            previous = rows[-1] if rows else None
            signed_by = carried_confirmations(previous, original.digest, expected_native_revision, choice)
            if actor_id in signed_by:
                _error('你已确认本人上传的原表，请等待其他上传人确认。')
            value['adoption'].update(owners=choice['owners'], confirmed=sorted(signed_by | {actor_id}))
    _check_packet(value)
    return PreparedOpeningReview(_KEY, _encoded(value), db.sync_session, db.sync_session.get_transaction(),
                                 db.sync_session.get_nested_transaction())


def review_values(row):
    if not isinstance(row.created_at, datetime) or row.created_at.tzinfo is None:
        _error()
    values = {key: deepcopy(getattr(row, key)) for key in ('employee_id', 'year', 'plan_id', 'plan_digest',
        'opening_digest', 'version', 'previous_id', 'previous_digest', 'request_key', 'reason', 'sources', 'created_by')}
    values['created_at'] = row.created_at.astimezone(timezone.utc).isoformat()
    return values


async def review_history(db, employee_id, year):
    """只核历史完整性，不占来源写闸；原来源是否当前可采用由source_status另核。"""
    _id(employee_id)
    if type(year) is not int or not 1900 <= year <= 9998:
        _error('请选择有效的年度')
    plans = await _plans(db, employee_id, year)
    rows = list((await db.scalars(select(AnnualOpeningReview).where(
        AnnualOpeningReview.employee_id == employee_id, AnnualOpeningReview.year == year)
        .order_by(AnnualOpeningReview.id).execution_options(populate_existing=True))).all())
    chains, requests = {}, set()
    latest = None
    for row in rows:
        try:
            _check_packet(row.sources)
            _check_signatures(row.sources, latest)
            latest = row
            value = row.sources
            normalized = value['normalized']
            original = plans[row.plan_id]
            anchor = _opening(original.opening_balance, year)
            prior = chains.get(row.opening_digest)
            if (not _valid_digest(row.digest) or not hmac.compare_digest(row.digest, signed(review_values(row)))
                    or row.request_key in requests or row.plan_digest != original.digest
                    or normalized['opening_anchor'] != anchor or row.opening_digest != normalized['opening_digest']
                    or value['employee_id'] != employee_id or value['year'] != year
                    or value['plan_id'] != row.plan_id or value['plan_digest'] != row.plan_digest
                    or value['actor_id'] != row.created_by or row.version != (prior.version + 1 if prior else 1)
                    or row.previous_id != (prior.id if prior else None)
                    or row.previous_digest != (prior.digest if prior else None)):
                _error()
            _text(row.request_key, 128); _text(row.reason, 500)
            requests.add(row.request_key); chains[row.opening_digest] = row
        except (KeyError, TypeError, ValueError, ArithmeticError):
            _error()
    return rows


async def source_status(db, row):
    """合法来源换版不抹去旧核对；历史损坏报错，当前不一致明确返回待重核。"""
    from app.services.annual_opening_native_sources import read_native_opening_wages
    from app.services.legacy_payroll_sources import historical_sources_by_reference
    rows = await review_history(db, row.employee_id, row.year)
    actual = next((item for item in rows if item.id == row.id), None)
    if actual is None:
        _error()
    value = actual.sources
    through = value['normalized']['opening_anchor']['through_period']
    external, current = await historical_sources_by_reference(db, row.employee_id, row.year,
        through, value['external_source_references'], require_current=False)
    # 调用0057验证完整历史引用，不把它返回的金额直接加到原有合计。
    if set(external) != {'expected_wages', 'historical_wages'}:
        _error()
    native = await read_native_opening_wages(db, row.employee_id, row.year, through)
    if not {item['detail_id'] for item in value['native_snapshots']} <= {item['detail_id'] for item in native['wages']}:
        _error('已保存核对所引用的系统原工资缺失或关联已变，请保留历史并联系HR检查')
    native_current = (native['revision'] == value['native_read_revision'])
    if native_current and value.get('adoption'):
        from app.services.annual_opening_adoption import choose, selection
        from app.services.legacy_payroll_sources import external_source_references, LegacyPayrollSourceChanged
        approval = value['adoption']
        # 已保存的所有原引用仍逐条校验。仅系统已覆盖月份的原表换版，不改变实际算薪依据。
        if current:
            choice = await choose(db, {w['period'] for w in native['wages']}, value['external_source_references'], external)
        else:
            try:
                refs = await external_source_references(db, row.employee_id, row.year, through)
                choice = await selection(db, native, refs)
            except LegacyPayrollSourceChanged:
                choice = None
        current = bool(choice and not choice['pending'] and approval['links'] == choice['links']
            and _used_months(approval['months']) == _used_months(choice['months'])
            and (approval['owners'] == choice['owners'] if 'owners' in approval
                 else not (choice['uploaders'] - {actual.created_by})))
        if awaiting_uploaders(actual):
            current = False
    return dict(history_valid=True, sources_current=current is True and native_current,
        native_current=native_current, external_current=current is True,
        status='CURRENT' if current is True and native_current else 'NEEDS_REVIEW')


async def append_review(db, *, prepared, plan_id, actor_id, request_key, reason, expected_previous_digest):
    """只追加，不commit；同请求同内容返回原记录，任何换期初/计划/办理人/内容均拒绝。"""
    _id(plan_id); _id(actor_id)
    request_key, reason = _text(request_key, 128), _text(reason, 500)
    value = _unpack(db, prepared)
    if value['plan_id'] != plan_id or value['actor_id'] != actor_id:
        _error('本次来源与原计划或办理人不一致，请重新核对')
    if expected_previous_digest is not None and not _valid_digest(expected_previous_digest):
        _error('上次核对依据未读完整，请重新打开')
    if db.new or db.dirty or db.deleted:
        _error('来源准备后还有未完成的修改，请重新核对，本次未保存')
    from app.services.legacy_payroll_sources import historical_sources_by_reference
    from app.services.annual_opening_native_sources import read_native_opening_wages
    through = value['normalized']['opening_anchor']['through_period']
    _, current = await historical_sources_by_reference(db, value['employee_id'], value['year'], through,
        value['external_source_references'], require_current=True)
    native = await read_native_opening_wages(db, value['employee_id'], value['year'], through)
    if current is not True or native['revision'] != value['native_read_revision']:
        _error('原工资来源已变化，请重新读取核对，本次未保存')
    plans = await _plans(db, value['employee_id'], value['year'])
    actual_plan = plans.get(plan_id)
    if (actual_plan is None or actual_plan.digest != value['plan_digest']
            or _opening(actual_plan.opening_balance, value['year']) != value['normalized']['opening_anchor']):
        _error('原计划或期初依据已经变化，请重新打开核对')
    actor = await db.scalar(select(User).where(User.id == actor_id).execution_options(populate_existing=True))
    if actor is None or actor.status != 'active' or actor.must_change_password:
        _error('本次操作账号已不可用，请重新登录')
    history = await review_history(db, value['employee_id'], value['year'])
    retry = await db.scalar(select(AnnualOpeningReview).where(AnnualOpeningReview.employee_id == value['employee_id'],
        AnnualOpeningReview.request_key == request_key).execution_options(populate_existing=True))
    if retry is not None:
        # 重试也核同员工其他年度/期初的历史，不能换一个锚点再采用旧请求号。
        await review_history(db, retry.employee_id, retry.year)
        if (retry.plan_id != plan_id or retry.created_by != actor_id or retry.sources != value or retry.reason != reason
                or retry.previous_digest != expected_previous_digest):
            _error('请求编号已用于另一份核对，不能重复保存不同内容')
        return retry, True
    chain = [row for row in history if row.opening_digest == value['normalized']['opening_digest']]
    previous = chain[-1] if chain else None
    _check_signatures(value, history[-1] if history else None)
    if expected_previous_digest != (previous.digest if previous else None):
        _error('逐月来源已由其他办理人更新，请重新读取后再核对')
    row = AnnualOpeningReview(employee_id=value['employee_id'], year=value['year'], plan_id=plan_id,
        plan_digest=value['plan_digest'], opening_digest=value['normalized']['opening_digest'], version=len(chain) + 1,
        previous_id=previous.id if previous else None, previous_digest=previous.digest if previous else None,
        request_key=request_key, reason=reason, sources=deepcopy(value), created_by=actor_id,
        created_at=datetime.now(timezone.utc))
    row.digest = signed(review_values(row))
    db.add(row)
    await db.flush()
    return row, False
