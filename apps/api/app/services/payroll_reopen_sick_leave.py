"""工资重开时重新核对病假，原核定与原工资一起保存。"""
from dataclasses import dataclass
import json
from types import SimpleNamespace

from sqlalchemy import select

from app.api.auth import ApiError
from app.models.payroll import PayrollDetailItem, PayrollTask
from app.models.sick_leave_payroll_review import SickLeavePayrollReview
from app.services.payroll_attendance_periods import saved_window
from app.services.payroll_calc import run_payroll
from app.services.rule_versions import digest
from app.services.sick_leave_pay import SickLeavePayConfigError
from app.services.sick_leave_payroll_flow import (
    ADOPTED_REVIEWS, LOCKED_REVIEW_REQUIRED, _locked_attendance_rows, apply_review, build_quote,
    detail_view, difference, needs_original_sick_review, original_reference,
)


@dataclass(frozen=True)
class ReopenSickReview:
    revision_id: int
    quote_only: bool = False
    # 试算和保存使用本次核对人的输入。重锁只用已校验的最新草稿。
    submitted: dict | None = None


async def _original_ref(db, original):
    """只核对原明细当时采用的记录，不用今天的设置重新解释旧单。"""
    if not await needs_original_sick_review(db, original):
        return None
    basis = original.sick_leave_pay_basis
    try:
        task = await db.get(PayrollTask, original.task_id)
        quote = basis['quote']
        review = await db.get(SickLeavePayrollReview, basis['review_id'])
        if (not review or review.detail_id != original.id or review.quote_ref != quote['quote_ref']
                or digest({k: v for k, v in quote.items() if k != 'quote_ref'}) != review.quote_ref):
            raise ValueError
        if original.revision_no == 1:
            adopted = json.loads(task.rule_snapshot)[ADOPTED_REVIEWS]
            if adopted[str(original.id)] != review.id:
                raise ValueError
        window = saved_window(original.period, original.attendance_period_basis)
        _locked_attendance_rows(basis, original.employee_id, task.scheme_id, original.period, window)
        lines = (await db.scalars(select(PayrollDetailItem).where(
            PayrollDetailItem.detail_id == original.id,
            PayrollDetailItem.item_code == quote['item_code']))).all()
        if (len(lines) != 1 or lines[0].amount != difference(basis) or lines[0].item_type != 'income'
                or (lines[0].formula_used or '').strip() != 'sick_leave_adjustment'):
            raise ValueError
        return digest([basis, review.reviewed_days, review.actor_id])
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError):
        raise ApiError('PAYROLL_REOPEN_TRIAL_NEEDS_REVIEW', LOCKED_REVIEW_REQUIRED, 409) from None


async def assess(db, context, original, attendance, scheme_id, day_count, items, fields):
    old_ref = await _original_ref(db, original)
    if not attendance.days and old_ref is None:
        if context.submitted is not None:
            raise SickLeavePayConfigError('本次病假记录已有变化，请重新核对。')
        return None
    if not context.quote_only and context.submitted is None:
        raise SickLeavePayConfigError('请先核对本次病假和原工资方案已计入的金额，再重新试算。')
    before = run_payroll(items, fields, tax=None,
                         allow_intermediate_negative_net=original.annual_payroll_basis is not None)
    quote = await build_quote(db, employee_id=original.employee_id, scheme_id=scheme_id,
        period=original.period, attendance=attendance, day_count=day_count, items=items,
        original=original_reference(before, fields))
    # 整期已没有需计入的病假时仍要求本人确认，不产生新的病假差额。
    if not attendance.days:
        quote['reason'] = None
    quote.pop('quote_ref')
    quote.update(revision_id=context.revision_id, original_detail_id=original.id, original_review_ref=old_ref)
    quote['quote_ref'] = digest(quote)
    basis = dict(status='pending', quote=quote, calculation=None, review_id=None)
    if context.quote_only:
        return detail_view(SimpleNamespace(status='draft', sick_leave_pay_basis=basis))
    submitted = context.submitted
    if (submitted['quote_ref'] != quote['quote_ref']
            or submitted['confirm_no_days'] != (not attendance.days)):
        raise SickLeavePayConfigError('病假、工资或参保资料已变化，请重新核对本次病假。')
    if attendance.days:
        result = await apply_review(db, quote, attendance, submitted['days'])
        basis.update(status='applied', calculation=result)
    elif submitted['days']:
        raise SickLeavePayConfigError('本期没有需要计薪的病假，请清空原核定后再确认。')
    else:
        basis = None
    return dict(submitted=submitted, basis=basis)


async def adopt(db, result, saved):
    """新核定只绑定新工资。原任务中记录的首次核定编号始终不改。"""
    assessed = result.calculation_basis.get('sick_leave')
    if not assessed or not assessed['basis']:
        return
    data = assessed['submitted']
    if saved.actor_user_id != data['actor_id']:
        raise ApiError('PAYROLL_REOPEN_TRIAL_CHANGED', '本次病假核对人有变化，请重新试算。', 409)
    review = SickLeavePayrollReview(detail_id=result.draft.id, version=1, actor_id=saved.actor_user_id,
        quote_ref=data['quote_ref'], reviewed_days=data['days'])
    db.add(review)
    await db.flush()
    result.draft.sick_leave_pay_basis = {**assessed['basis'], 'review_id': review.id}
