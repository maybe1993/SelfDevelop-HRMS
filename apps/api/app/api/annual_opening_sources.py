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
ITEM_MESSAGES = {
    'not_income': '本项是扣款或统计内容，不算作税前年度款。',
    'annual_candidate': '本项单独列出了年度款，请核对金额，并检查是否已经计入年度工资核算。',
    'original_detail_required': '这项收入还不能确认，请先补齐原工资明细，再核对年度款。',
    'hr_review_required': '请查看原工资明细，核对这项收入有没有年度款；没有的也要核对清楚。',
}
ISSUE_MESSAGES = {
    'FORMULA_SNAPSHOT_INCOMPLETE': '工资项目与当时的计算说明不齐或对不上，请补齐原工资明细后再核对。',
    'INCOME_ITEMS_MISSING': '原工资缺少收入明细，请先补齐，不能因此当作没有年度款。',
    'INVALID_ORIGINAL_PERIOD': '原工资的月份不正确，请核对并补齐当时的年月。',
    'LOCK_STATE_MISMATCH': '这份工资尚未完成锁定，或锁定状态对不上，请先核对原工资。',
    'TASK_PERIOD_MISMATCH': '这份工资与所属工资批次的月份不一致，请核对当时的工资记录。',
    'ORIGINAL_WAGE_LINK_REQUIRES_REVIEW': '当前工资与原明细或重新锁定记录对不上，请先核对工资版本。',
    'ORIGINAL_INCOME_DETAIL_REQUIRED': '部分收入暂时不能确认，请先补齐原工资明细，再核对整份工资。',
    'INCOME_TOTAL_MISMATCH': '收入明细加起来与原应发工资不一致，请补齐明细并重新核对。',
    'ANNUAL_ADOPTION_MISMATCH': '年度工资核算记录与这份工资对不上，请核对当时的记录。',
    'ANNUAL_ADOPTION_MISSING': '这份工资带有年度核算资料，但找不到对应记录。请先核对当时的工资，暂不能计入接续。',
    'ORIGINAL_TAX_BASIS_MISSING': '缺少当时个税、个人社保或公积金的核对资料，请补齐后再核对。',
    'ORIGINAL_TAX_REQUIRES_REVIEW': '原个税或个人缴费中有负数，请保留原记录，并补充当时的核对说明。',
}


def _wage_message(wage):
    if wage.get('replaced_by') is not None or wage.get('prior_annual_id') is not None:
        return wage['message']
    if wage['annual_adoptions']:
        return '这份工资关联了年度核算记录，请先核对，接续时不要重复计算。'
    return '请逐项核对有没有年度款；没有的也要核对清楚。'


def _adoption_message(row):
    return ('这份工资已计入年度工资核算，接续旧工资时不能再算一次。'
        if row['snapshot_matches'] else '年度核算记录与这份工资对不上，请核对当时的记录。')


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
            needs_original_detail=row['classification'] == 'original_detail_required',
            message=ITEM_MESSAGES.get(row['classification'], row['message']))
            for row in wage['items']],
        adjustments=[dict(id=row['id'], adjust_type=row['adjust_type'],
            adjust_type_label=ADJUSTMENT_LABELS.get(row['adjust_type'], '待核对'), amount=row['amount'],
            tax_effect=row['tax_effect'], status=row['status'], status_label=ADJUSTMENT_STATUS.get(row['status'], '待核对'))
            for row in wage['snapshot']['adjustments']],
        annual_adoptions=[dict(record_id=row['id'], period=row.get('period'),
            concentrated_amount=row.get('concentrated_amount'), snapshot_matches=row['snapshot_matches'], message=_adoption_message(row))
            for row in wage['annual_adoptions']],
        issues=[dict(code=row['code'], message=ISSUE_MESSAGES.get(row['code'], row['message'])) for row in wage['issues']],
        can_select_for_opening=wage['can_select_for_opening'],
        can_confirm_no_annual_income=wage['can_confirm_no_annual_income'],
        annual_item_candidate_ids=wage['annual_item_candidate_ids'],
        candidate_annual_amount=wage['candidate_annual_amount'], no_annual_income=None, message=_wage_message(wage))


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
        raise ApiError('ANNUAL_OPENING_REQUIRED', '请先在“年度发放计划”中核对并保存所选年份的接续月份和期初金额；如无保存权限，请联系薪资专员。', 409)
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
    message = '请逐份查看原工资，核对有没有年度款；没有的也要核对清楚。本页仅供查看。'
    if source['status'] == 'NEEDS_REVIEW':
        message = '部分原工资资料不齐或对不上，请按下方提示补齐资料，再刷新核对。'
    elif not months:
        message = ('这个接续范围内没有查到已锁定工资。请核对是否还有外部历史工资资料，不能据此认定没有年度款。'
            if Decimal(opening['paid_annual']) > 0 else '这个接续范围内没有查到已锁定工资，请核对原资料。本页尚未确认是否有年度款。')
    return dict(employee_id=employee_id, year=year, plan_id=current.id, plan_version=current.version,
        plan_digest=current.digest, opening=dict(through_period=opening['through_period'], paid_annual=opening['paid_annual']),
        native_read_revision=source['revision'], status=source['status'],
        months=[dict(period=period, wages=values) for period, values in sorted(months.items())],
        wage_count=len(source['wages']), excluded_wages=[dict(detail_id=row['detail_id'], task_id=row['task_id'],
            period=row['period'], reason_code=row['reason'],
            message='这份工资还未锁定，暂不能用来核对已发年度款。' if row['reason'] == 'NOT_LOCKED' else row['message']) for row in source['excluded_wages']],
        read_only=True, confirmation_saved=False, message=message)
