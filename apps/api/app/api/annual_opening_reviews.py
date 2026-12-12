"""薪资专员逐月确认历史工资。系统原工资优先，缺少的月份才用核实后的原表。"""
import hmac
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, get_current_principal
from app.api.annual_payments import _verify
from app.core.login_access import LoginAccessError, current_login
from app.models.annual_opening_review import AnnualOpeningReview
from app.models.annual_payment import AnnualPaymentPlan
from app.models.system import Employee
from app.services import annual_opening_review_store as store
from app.services.annual_opening_native_sources import NativeOpeningSourceError, read_native_opening_wages
from app.services.annual_opening_source_review import OpeningSourceReviewError, _hash, _opening
from app.services.annual_payment_ledger import signed
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.legacy_payroll_sources import (
    LegacyPayrollSourceError, external_source_references, lock_sources,
)

router = APIRouter(prefix='/api/v1/hr/employees', tags=['payroll'])
POLICY = 'annual-opening-native-confirmation-api-v1'
PositiveId = Annotated[int, Field(strict=True, gt=0)]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
DOMAIN_ERRORS = (store.OpeningReviewStoreError, OpeningSourceReviewError,
                 NativeOpeningSourceError, LegacyPayrollSourceError)


class NativeConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    detail_id: PositiveId
    expected_snapshot_digest: Digest
    item_ids: list[PositiveId]
    no_annual_income: StrictBool
    reason: str = Field(min_length=1, max_length=500)
    reference: str = Field(min_length=1, max_length=500)


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    plan_id: PositiveId
    plan_digest: Digest
    expected_configuration_token: Digest
    native_read_revision: Digest
    expected_previous_digest: Digest | None
    confirmations: list[NativeConfirmation]
    adopt_for_payroll: StrictBool = False
    request_key: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)


def _require_read(principal):
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    require_visible(principal, 'payroll:view_amount', 'payroll')


def _require_write(principal):
    _require_read(principal)
    if not principal.has_permission('salary:write'):
        raise Forbidden('salary:write')


async def _final_access(request, db, principal, employee_id, *, write=False):
    # store已持有办理人行锁时也重新读取Redis；实际INSERT等待后不能沿用旧登录。
    await current_login(request, db, lock=True)
    fresh = await get_current_principal(request, db)
    if fresh.user_id != principal.user_id:
        raise LoginAccessError()
    (_require_write if write else _require_read)(fresh)
    if fresh.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == fresh.employee_id)
            .execution_options(populate_existing=True))
    await (await employee_access(db, fresh)).employee(db, employee_id)
    return fresh


UPLOADER_NOTICE = '只有上传本次所用原表的薪资专员才能确认。请核对原表的上传人。'


def _uploader_allowed(value, user_id):
    return not value.get('uploaders') or user_id in value['uploaders'] - value['confirmed']


PARTIAL_NOTICE = '本次仅确认本人上传的原表。全部上传人确认后才能用于算薪，请以最新核对结果为准。'


async def _state(db, employee_id, year):
    plans = list((await db.scalars(select(AnnualPaymentPlan).where(
        AnnualPaymentPlan.employee_id == employee_id, AnnualPaymentPlan.year == year)
        .order_by(AnnualPaymentPlan.version).execution_options(populate_existing=True))).all())
    _verify(plans)
    plan = plans[-1] if plans else None
    reviews = await store.review_history(db, employee_id, year)
    if plan is None or plan.opening_balance is None:
        return dict(plan=plan, opening=None, opening_digest=None, reviews=reviews,
            native=None, external=[], previous=None, configuration_token=None,
            status='OPENING_REQUIRED', message='请先保存本年的接续月份、已发金额和待扣款；已有核对历史仍保留。')
    opening = _opening(plan.opening_balance, year)
    opening_digest = _hash(dict(employee_id=employee_id, year=year, opening=opening))
    native = await read_native_opening_wages(db, employee_id, year, opening['through_period'])
    external = await external_source_references(db, employee_id, year, opening['through_period'])
    chain = [row for row in reviews if row.opening_digest == opening_digest]
    previous = chain[-1].digest if chain else None
    eligible = [row for row in native['wages'] if row['can_select_for_opening']]
    from app.services.annual_opening_adoption import selection
    choice = await selection(db, native, external)
    if choice['pending']:
        status, message = 'PENDING_EXTERNAL_DOCUMENTS', '发现外部历史工资资料。请先补齐可取用的原件并核对；只有摘要不能确认，本次暂不保存。'
    elif native['status'] == 'NEEDS_REVIEW':
        status, message = 'NEEDS_REVIEW', '本系统部分原工资资料还不能完整核对，请先补齐原细项。'
    elif not eligible and not choice['bundle']['historical_wages']:
        status, message = 'NEEDS_ORIGINAL_WAGES', '没有可用于本次补录的系统原工资，不能按0保存；已用于年度工资的记录不能重复计入旧期初。'
    else:
        status, message = 'REVIEW_REQUIRED', '请逐月核对已发年度款。同月以系统工资为准，缺少的月份才用原表。确认后用于后续算薪，不改原工资。'
    token = signed(dict(policy=POLICY, employee_id=employee_id, year=year, plan_id=plan.id,
        plan_digest=plan.digest, opening_digest=opening_digest, native_revision=native['revision'],
        external=external, document_links=choice['links'], reviews=[dict(id=row.id, digest=row.digest) for row in reviews]))
    confirmed = store.carried_confirmations(reviews[-1] if reviews else None, plan.digest, native['revision'], choice)
    return dict(plan=plan, opening=opening, owners=choice['owners'], confirmed=confirmed, opening_digest=opening_digest, reviews=reviews,
        native=native, external=external, external_months=choice['months'], uploaders=choice['uploaders'], previous=previous, configuration_token=token,
        status=status, message=message)


def _review_view(row, *, status, message, current_plan_id, current_opening_digest):
    if store.awaiting_uploaders(row):
        status, message = 'AWAITING_UPLOADERS', PARTIAL_NOTICE
    value = row.sources['normalized']
    return dict(id=row.id, year=row.year, version=row.version, plan_id=row.plan_id,
        plan_digest=row.plan_digest, opening_digest=row.opening_digest, digest=row.digest,
        previous_id=row.previous_id, previous_digest=row.previous_digest, request_key=row.request_key,
        reason=row.reason, created_by=row.created_by, created_at=row.created_at.isoformat(),
        opening=dict(through_period=value['opening_anchor']['through_period'], paid_annual=value['paid_annual']),
        months=[dict(period=month['period'], amount=month['amount'], wage_count=len(month['wage_ids']))
                for month in value['months']], status=status, message=message,
        external_documents_pending=bool(row.sources['external_source_references'] and not row.sources.get('adoption')),
        is_current_plan=row.plan_id == current_plan_id, matches_current_opening=row.opening_digest == current_opening_digest,
        payroll_integration=bool(row.sources.get('adoption')) and not store.awaiting_uploaders(row))


async def _history_view(db, row, current):
    context = dict(current_plan_id=current['plan'].id if current['plan'] else None,
                   current_opening_digest=current['opening_digest'])
    if store.awaiting_uploaders(row):
        return _review_view(row, status='AWAITING_UPLOADERS', message=PARTIAL_NOTICE, **context)
    if row.sources['external_source_references'] and not row.sources.get('adoption'):
        return _review_view(row, status='PENDING_EXTERNAL_DOCUMENTS',
            message='这份记录含外部来源，仍待补齐可取用的原件；摘要不能代替原件核实。', **context)
    status = await store.source_status(db, row)
    if row.opening_digest != current['opening_digest']:
        return _review_view(row, status='OTHER_OPENING',
            message='这份核对对应以前的已发金额和待扣款，历史仍保留；当前计划需要另行核对。', **context)
    return _review_view(row, status='CURRENT' if status['sources_current'] else 'NEEDS_REVIEW',
        message=('历史来源与确认时一致。请以最近一次确认作为算薪依据。' if row.sources.get('adoption')
                 else '本系统原工资与已保存核对一致，尚未用于计算工资。') if status['sources_current']
        else '原工资来源已有变化，旧核对记录保留，请重新读取核对。', **context)


def _canonical_confirmations(rows):
    result = []
    seen = set()
    for row in rows:
        value = row.model_dump()
        if value['detail_id'] in seen or len(value['item_ids']) != len(set(value['item_ids'])):
            raise store.OpeningReviewStoreError('同一原工资或项目重复确认，请核对后只保留一次')
        seen.add(value['detail_id'])
        for key in ('reason', 'reference'):
            value[key] = value[key].strip()
            if not value[key] or value[key] == '***':
                raise store.OpeningReviewStoreError('请补齐本次核对说明和原资料核对凭据')
        value['item_ids'] = sorted(value['item_ids'])
        result.append(value)
    return sorted(result, key=lambda value: value['detail_id'])


def _saved_confirmations(row):
    result = []
    for wage in row.sources['normalized']['wages']:
        for channel in wage['channels']:
            if channel['kind'] != 'system_wage':
                continue
            review = channel['hr_review']
            result.append(dict(detail_id=channel['detail_id'], expected_snapshot_digest=channel['native_snapshot_digest'],
                item_ids=sorted(item['item_id'] for item in wage['items'] if item['channel_id'] == channel['channel_id']),
                no_annual_income=wage['no_annual_income'], reason=review['reason'], reference=review['reference']))
    return sorted(result, key=lambda value: value['detail_id'])


def _check_retry(row, payload, actor_id, confirmations):
    if (row.created_by != actor_id or row.plan_id != payload.plan_id or row.plan_digest != payload.plan_digest
            or bool(row.sources.get('adoption')) != payload.adopt_for_payroll or row.reason != payload.reason.strip()
            or row.previous_digest != payload.expected_previous_digest
            or row.sources['native_read_revision'] != payload.native_read_revision
            or _saved_confirmations(row) != confirmations):
        raise store.OpeningReviewStoreError('这次提交已经保存过其他内容，请重新打开核对')


def _check_current(value, payload):
    if value['status'] != 'REVIEW_REQUIRED':
        raise ApiError('ANNUAL_OPENING_REVIEW_INCOMPLETE', value['message'], 409)
    if (value['plan'].id != payload.plan_id or value['plan'].digest != payload.plan_digest
            or not hmac.compare_digest(value['configuration_token'], payload.expected_configuration_token)
            or value['native']['revision'] != payload.native_read_revision
            or value['previous'] != payload.expected_previous_digest):
        raise ApiError('ANNUAL_OPENING_SOURCES_CHANGED', '年薪发放计划、原工资或核对记录已变化，请重新读取后核对', 409)


@router.get('/{employee_id}/annual-opening-sources/reviews')
async def read_reviews(employee_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
                       year: int = Query(ge=1900, le=9998), page: int = Query(1, ge=1),
                       page_size: int = Query(20, ge=1, le=100)):
    _require_read(principal)
    await (await employee_access(db, principal)).employee(db, employee_id)
    try:
        value = await _state(db, employee_id, year)
        latest = list(reversed(value['reviews']))
        items = [await _history_view(db, row, value) for row in latest[(page - 1) * page_size:page * page_size]]
        current = bool(latest and latest[0].sources.get('adoption')
            and latest[0].opening_digest == value['opening_digest']
            and (await store.source_status(db, latest[0]))['sources_current'])
        fresh = await _final_access(request, db, principal, employee_id)
        different = value['status'] == 'REVIEW_REQUIRED' and not _uploader_allowed(value, fresh.user_id)
        can_save = fresh.has_permission('salary:write') and value['status'] == 'REVIEW_REQUIRED' and not different
        progress = {}
        message = UPLOADER_NOTICE if different else value['message']
        if (value['status'] == 'REVIEW_REQUIRED' and fresh.has_permission('salary:write')
                and len(value['uploaders']) > 1 and fresh.user_id in value['uploaders']):
            progress = dict(my_periods=sorted({item['period'] for item in value['owners']
                if item['user_id'] == fresh.user_id}), pending_uploaders=0 if current else
                len(value['uploaders'] - value['confirmed']))
            if different:
                message = '你已确认本人上传的原表，请等待其他上传人确认。'
            elif current:
                message = '所有原表均已确认。重新发起核对后，须等各位上传人再次确认才能算薪。'
            else:
                message = '请核对系统工资和年度款合计，只确认本人上传的补缺原表。'
        return dict(employee_id=employee_id, year=year, plan_id=value['plan'].id if value['plan'] else None,
            plan_version=value['plan'].version if value['plan'] else None, plan_digest=value['plan'].digest if value['plan'] else None,
            opening=dict(through_period=value['opening']['through_period'], paid_annual=value['opening']['paid_annual']) if value['opening'] else None,
            opening_digest=value['opening_digest'], native_read_revision=value['native']['revision'] if value['native'] else None,
            expected_previous_digest=value['previous'], configuration_token=value['configuration_token'] if can_save else None,
            status=value['status'], can_save=can_save, total=len(latest), items=items,
            external_documents_pending=value['status'] == 'PENDING_EXTERNAL_DOCUMENTS',
            external_months=value.get('external_months', []) if can_save else [],
            adoption_available=can_save, payroll_integration=current, message=message, **progress)
    except DOMAIN_ERRORS as exc:
        # 登录在业务等待中失效时，优先按真实登录失效处理，不伪装成资料错误。
        await current_login(request, db)
        raise ApiError('ANNUAL_OPENING_REVIEW_REQUIRED', str(exc), 409) from None


@router.post('/{employee_id}/annual-opening-sources/reviews', status_code=201)
async def create_review(employee_id: int, payload: ReviewCreate, request: Request, db: DbSession,
                        principal: CurrentPrincipal, year: int = Query(ge=1900, le=9998)):
    _require_write(principal)
    await (await employee_access(db, principal)).employee(db, employee_id)
    try:
        confirmations = _canonical_confirmations(payload.confirmations)
        # 必须先于Employee/User锁；与0057及store保持唯一顺序。
        await lock_sources(db)
        value = await _state(db, employee_id, year)
        existing = await db.scalar(select(AnnualOpeningReview).where(
            AnnualOpeningReview.employee_id == employee_id, AnnualOpeningReview.request_key == payload.request_key.strip())
            .execution_options(populate_existing=True))
        if existing is not None:
            await store.review_history(db, existing.employee_id, existing.year)
            if existing.year != year:
                raise store.OpeningReviewStoreError('这次提交已经用于另一年度，请重新打开核对')
            _check_retry(existing, payload, principal.user_id, confirmations)
            item = await _history_view(db, existing, value)
            await _final_access(request, db, principal, employee_id, write=True)
            return dict(id=existing.id, idempotent=True, review=item, payroll_integration=item['payroll_integration'],
                message='这份核对已经保存，本次只回读原记录，没有重复保存。')
        if payload.adopt_for_payroll and not _uploader_allowed(value, principal.user_id):
            raise Forbidden('salary:write', UPLOADER_NOTICE)
        _check_current(value, payload)
        if not payload.adopt_for_payroll and (value['external'] or any(row.sources.get('adoption') for row in value['reviews'])):
            raise store.OpeningReviewStoreError('请重新打开逐月核对，确认本次采用的工资来源。')
        proof = await store.prepare_review_sources(db, plan_id=payload.plan_id, actor_id=principal.user_id,
            expected_native_revision=payload.native_read_revision, confirmations=confirmations,
            expected_external_references=value['external'], adopt_for_payroll=payload.adopt_for_payroll)
        await _final_access(request, db, principal, employee_id, write=True)
        # 等待员工/办理人行后，再核最新计划；不能把另一份已过期计划存成当前核对。
        _check_current(await _state(db, employee_id, year), payload)
        row, replay = await store.append_review(db, prepared=proof, plan_id=payload.plan_id,
            actor_id=principal.user_id, request_key=payload.request_key, reason=payload.reason,
            expected_previous_digest=payload.expected_previous_digest)
        await db.flush()
        await _final_access(request, db, principal, employee_id, write=True)
        await db.commit()
        message = ('已确认，本次核对用于后续算薪。原工资和已锁定工资保留。' if payload.adopt_for_payroll
                   else '逐月来源核对已保存，未改写原工资或发薪。')
        if store.awaiting_uploaders(row):
            message = PARTIAL_NOTICE
        return dict(id=row.id, idempotent=replay,
            review=_review_view(row, status='SAVED', message=message,
                current_plan_id=row.plan_id, current_opening_digest=row.opening_digest),
            payroll_integration=payload.adopt_for_payroll and not store.awaiting_uploaders(row), message=message)
    except DOMAIN_ERRORS as exc:
        # 登录在业务等待中失效时，优先按真实登录失效处理，不伪装成资料错误。
        await current_login(request, db)
        raise ApiError('ANNUAL_OPENING_REVIEW_REQUIRED', str(exc), 409) from None
