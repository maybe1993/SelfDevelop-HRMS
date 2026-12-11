"""工资草稿病假核对版本的存取，由调用方核对权限、报价和工资项目。"""
from datetime import date
import json
import re

from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollTask
from app.models.sick_leave_payroll_review import SickLeavePayrollReview
from app.services.sick_leave_pay import SickLeavePayConfigError


class SickLeavePayrollReviewConflict(SickLeavePayConfigError):
    """工资核对页面所用的明细或版本已经变化。"""


def _latest_for(detail_id):
    return select(SickLeavePayrollReview).where(SickLeavePayrollReview.detail_id == detail_id)


async def latest_review(db, detail_id):
    return await db.scalar(_latest_for(detail_id).order_by(SickLeavePayrollReview.version.desc()).limit(1)
                           .execution_options(populate_existing=True))


def _reviewed_json(days):
    if not isinstance(days, (list, tuple)) or not days:
        raise SickLeavePayConfigError('请至少核对一天病假工资后再保存。')
    try:
        # 保留上层已核对的数据，包括金额和时长的十进制原文，不用浮点数转换。
        saved = json.loads(json.dumps(days, ensure_ascii=False, allow_nan=False))
        unique_days = set()
        for day in saved:
            value = day['day']
            if date.fromisoformat(value).isoformat() != value or value in unique_days:
                raise ValueError
            unique_days.add(value)
            codes = day['source_item_codes']
            if not isinstance(codes, list) or any(not isinstance(code, str) or not code.strip() for code in codes):
                raise ValueError
        return sorted(saved, key=lambda entry: entry['day'])
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise SickLeavePayConfigError('病假工资核对的日期、工资项目或保存格式无法核对，请重新读取后再保存。') from None


async def save_review(db, *, detail_id, quote_ref, reviewed_days, actor_id, expected_version_id):
    """调用方在已持有工资任务事务锁时调用，返回当前修订并留给调用方提交。"""
    if not isinstance(quote_ref, str) or re.fullmatch(r'[0-9a-f]{64}', quote_ref) is None:
        raise SickLeavePayConfigError('本次工资试算的核对编号无效，请重新读取。')
    if type(actor_id) is not int or actor_id <= 0:
        raise SickLeavePayConfigError('找不到本次核对的操作人，请重新登录。')
    if expected_version_id is not None and (type(expected_version_id) is not int or expected_version_id <= 0):
        raise SickLeavePayrollReviewConflict('病假工资核对的版本无效，请刷新后再保存。')
    saved_days = _reviewed_json(reviewed_days)
    target = (await db.execute(select(PayrollDetail.status, PayrollTask.status)
              .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
              .where(PayrollDetail.id == detail_id).with_for_update(of=PayrollDetail))).one_or_none()
    if target is None or target[0] != 'draft' or target[1] not in ('draft', 'calculated'):
        raise SickLeavePayrollReviewConflict('这份工资明细已锁定或不再是有效草稿，请刷新工资任务。')

    previous = await latest_review(db, detail_id)
    previous_id = previous.id if previous is not None else None
    if (previous is not None and previous.quote_ref == quote_ref and previous.actor_id == actor_id
            and previous.reviewed_days == saved_days):
        if expected_version_id == previous_id:
            return previous
        # 只重放当前版本的同一请求，已经被更新覆盖的版本不能作为当前依据返回。
        predecessor_id = None
        if previous.version > 1:
            predecessor_id = await db.scalar(_latest_for(detail_id).with_only_columns(SickLeavePayrollReview.id)
                .where(SickLeavePayrollReview.version == previous.version - 1))
        if expected_version_id == predecessor_id:
            return previous
    if expected_version_id != previous_id:
        raise SickLeavePayrollReviewConflict('病假工资已保存新的核对版本，请重新读取后再保存。')

    review = SickLeavePayrollReview(detail_id=detail_id, version=previous.version + 1 if previous else 1,
        quote_ref=quote_ref, reviewed_days=saved_days, actor_id=actor_id)
    db.add(review)
    await db.flush()
    return review
