"""在现有锁顺序内登记逐人工资修订档案。后续入口负责重算及过账。"""

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import ApiError
from app.api.deps import Forbidden, NotFound, Unauthenticated, get_current_principal
from app.core.login_access import current_login
from app.models.payroll import PayrollTask
from app.models.payroll_reopen import PayrollReopenRevision
from app.services.attendance_freshness import lock_employees, lock_payroll_key, lock_sources
from app.services.payroll_reopen_eligibility import preview_payroll_reopen
from app.services.permissions import Principal


REOPEN_PERMISSION = 'payroll:reopen'
MISSING_PAYROLL = '没有找到可查看的原锁定工资。'
REQUEST_CONFLICT = '本次请求编号已用于其他内容，请重新打开后核对。'


async def register_payroll_reopen_revision(
    db: AsyncSession, request: Request, principal: Principal, *,
    task_id: int, employee_id: int, request_key: str, reason: str,
) -> PayrollReopenRevision:
    """保存待核对的修订档案。调用方提交事务，并负责后续完整的办理规程。"""
    if not principal.has_permission(REOPEN_PERMISSION):
        raise Forbidden(REOPEN_PERMISSION)
    request_key, reason = request_key.strip(), reason.strip()
    if not 1 <= len(request_key) <= 160 or not 1 <= len(reason) <= 300:
        raise ApiError('PAYROLL_REOPEN_REQUEST_INVALID', '请填写重开原因（最多 300 字）后重试。', 422)

    rows = await preview_payroll_reopen(db, principal, task_id, [employee_id])
    if not rows:
        raise NotFound(MISSING_PAYROLL)
    task_key = await db.scalar(select(PayrollTask.idempotency_key).where(PayrollTask.id == task_id))
    if task_key is None:
        raise NotFound(MISSING_PAYROLL)

    await lock_sources(db)
    await lock_payroll_key(db, task_key)
    people = {value for value in (employee_id, principal.employee_id) if value is not None}
    await lock_employees(db, people, no_key=True)
    session, _ = await current_login(request, db, lock=True)
    if session['user_id'] != principal.user_id:
        raise Unauthenticated()
    principal = await get_current_principal(request, db)
    if not principal.has_permission(REOPEN_PERMISSION):
        raise Forbidden(REOPEN_PERMISSION)
    rows = await preview_payroll_reopen(db, principal, task_id, [employee_id])
    if not rows:
        raise NotFound(MISSING_PAYROLL)
    target = rows[0]
    request_match = select(PayrollReopenRevision).where(
        PayrollReopenRevision.actor_user_id == principal.user_id,
        PayrollReopenRevision.request_key == request_key,
    )
    existing = await db.scalar(request_match)
    if existing:
        if existing.original_detail_id == target.detail_id and existing.reason == reason:
            return existing
        raise ApiError('PAYROLL_REOPEN_REQUEST_CONFLICT', REQUEST_CONFLICT, 409)
    if not target.eligible:
        if target.status == 'next_month_started':
            raise ApiError('PAYROLL_REOPEN_NEXT_MONTH_STARTED', '该员工下月工资已经试算，本期不能重开。', 409)
        raise ApiError('PAYROLL_REOPEN_PERIOD_NEEDS_REVIEW', '原工资月份需要核对，本次未登记重开。', 409)

    # 0108 的原明细均为第 1 版。后续开放替代明细时再从链头接续。
    stmt = insert(PayrollReopenRevision).values(
        original_detail_id=target.detail_id,
        revision_no=2,
        actor_user_id=principal.user_id,
        actor_login=principal.username,
        request_key=request_key,
        reason=reason,
    ).on_conflict_do_nothing().returning(PayrollReopenRevision)
    saved = await db.scalar(stmt)
    if saved:
        return saved
    if await db.scalar(request_match):
        raise ApiError('PAYROLL_REOPEN_REQUEST_CONFLICT', REQUEST_CONFLICT, 409)
    raise ApiError('PAYROLL_REOPEN_ALREADY_REGISTERED', '原工资已有待核对的修订档案，请查看该员工的原记录。', 409)
