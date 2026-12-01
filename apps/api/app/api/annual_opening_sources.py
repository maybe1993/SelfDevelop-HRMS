"""HR核对实际原工资的只读入口；不返回内部原件或保存来源确认。"""
from decimal import Decimal

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.models.annual_payment import AnnualPaymentPlan
from app.services.annual_opening_native_sources import NativeOpeningSourceError, read_native_opening_wages
from app.services.annual_payroll import checked_opening
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible

router = APIRouter(prefix='/api/v1/hr/employees', tags=['payroll'])
ITEM_LABELS = {'income': '收入', 'deduction': '扣款', 'statistical': '统计', 'tax': '税款'}
ADJUSTMENT_LABELS = {'supplement': '补发', 'reversal': '冲回', 'correction': '更正'}
DETAIL_LABELS = {'locked': '已锁定', 'adjusted': '已调整'}
ADJUSTMENT_STATUS = {'pending': '待审批', 'approved': '已通过', 'rejected': '已驳回', 'cancelled': '已取消'}


def _wage_view(wage):
    detail = wage['snapshot']['detail']
    candidates = set(wage['annual_item_candidate_ids'])
    return dict(detail_id=wage['detail_id'], task_id=wage['task_id'], period=wage['period'],
        status=detail['status'], status_label=DETAIL_LABELS.get(detail['status'], '待核对'),
        gross_pay=detail['gross_pay'], net_pay=detail['net_pay'],
        original_tax={key: wage['original_tax'][key] for key in ('income_tax', 'si_employee', 'hf_employee')},
        native_snapshot_digest=wage['native_snapshot_digest'],
        items=[dict(item_id=row['id'], name=row['item_name'], amount=row['amount'],
            item_type=row['item_type'], item_type_label=ITEM_LABELS.get(row['item_type'], '待核对'),
            is_annual_candidate=row['id'] in candidates,
            needs_original_detail=row['classification'] == 'original_detail_required', message=row['message'])
            for row in wage['items']],
        adjustments=[dict(id=row['id'], adjust_type=row['adjust_type'],
            adjust_type_label=ADJUSTMENT_LABELS.get(row['adjust_type'], '待核对'), amount=row['amount'],
            tax_effect=row['tax_effect'], status=row['status'], status_label=ADJUSTMENT_STATUS.get(row['status'], '待核对'))
            for row in wage['snapshot']['adjustments']],
        annual_adoptions=[dict(record_id=row['id'], period=row.get('period'),
            concentrated_amount=row.get('concentrated_amount'), snapshot_matches=row['snapshot_matches'], message=row['message'])
            for row in wage['annual_adoptions']],
        issues=[dict(code=row['code'], message=row['message']) for row in wage['issues']],
        can_select_for_opening=wage['can_select_for_opening'],
        can_confirm_no_annual_income=wage['can_confirm_no_annual_income'],
        annual_item_candidate_ids=wage['annual_item_candidate_ids'],
        candidate_annual_amount=wage['candidate_annual_amount'], no_annual_income=None, message=wage['message'])


@router.get('/{employee_id}/annual-opening-sources/native')
async def native_sources(employee_id: int, db: DbSession, principal: CurrentPrincipal,
                         year: int = Query(ge=1900, le=9998)):
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    await (await employee_access(db, principal)).employee(db, employee_id)
    # 此入口用于核对金额；无金额显示许可不返回核对清单、摘要或任何原件。
    require_visible(principal, 'payroll:view_amount', 'payroll')
    plans = list((await db.scalars(select(AnnualPaymentPlan).where(
        AnnualPaymentPlan.employee_id == employee_id, AnnualPaymentPlan.year == year)
        .order_by(AnnualPaymentPlan.version).execution_options(populate_existing=True))).all())
    from app.api.annual_payments import _verify
    _verify(plans)
    if not plans or plans[-1].opening_balance is None:
        raise ApiError('ANNUAL_OPENING_REQUIRED', '请先核对并保存本年的接续月份和期初资料，再读取原工资', 409)
    current = plans[-1]
    try:
        opening = checked_opening(current.opening_balance, year, employee_id)
    except ValueError as exc:
        raise ApiError('ANNUAL_OPENING_REVIEW_REQUIRED', str(exc), 409) from None
    try:
        source = await read_native_opening_wages(db, employee_id, year, opening['through_period'])
    except NativeOpeningSourceError as exc:
        raise ApiError('ANNUAL_OPENING_REVIEW_REQUIRED', str(exc), 409) from None
    months = {}
    for row in source['wages']:
        months.setdefault(row['period'], []).append(_wage_view(row))
    message = '请逐份核对原工资和收入项目；本单无年度款也需明确确认，本页不会保存或发薪。'
    if source['status'] == 'NEEDS_REVIEW':
        message = '部分原资料还不能完整核对，请先按提示补齐原细项，本次没有保存来源。'
    elif not months:
        message = ('本系统没有找到接续范围内的已锁定工资；请核对是否需要补外部历史资料，不能按0采用。'
            if Decimal(opening['paid_annual']) > 0 else '本系统没有找到接续范围内的已锁定工资；请确认原资料范围，本次未自动确认无年度款。')
    return dict(employee_id=employee_id, year=year, plan_id=current.id, plan_version=current.version,
        plan_digest=current.digest, opening=dict(through_period=opening['through_period'], paid_annual=opening['paid_annual']),
        native_read_revision=source['revision'], status=source['status'],
        months=[dict(period=period, wages=values) for period, values in sorted(months.items())],
        wage_count=len(source['wages']), excluded_wages=[dict(detail_id=row['detail_id'], task_id=row['task_id'],
            period=row['period'], reason_code=row['reason'], message=row['message']) for row in source['excluded_wages']],
        read_only=True, confirmation_saved=False, message=message)
