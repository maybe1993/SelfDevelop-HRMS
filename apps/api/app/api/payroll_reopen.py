"""按员工登记、查看和取消工资重开。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.api.payroll import CalculateRequest, SickLeaveReviewDayRequest, _calculate_payroll
from app.services.payroll_reopen_sick_leave import ReopenSickReview
from app.models.payroll_reopen import PayrollReopenRevision
from app.services.payroll_reopen import (
    REOPEN_PERMISSION, cancel_payroll_reopen_revision, locked_reopen_trial_target, register_payroll_reopen_revision,
)
from app.services.payroll_reopen_eligibility import list_payroll_reopen_employees, preview_payroll_reopen
from app.services.payroll_reopen_tax import check_payroll_reopen_tax


router = APIRouter(prefix='/api/v1/payroll/tasks', tags=['payroll-reopen'])
EmployeeId = Annotated[int, Field(gt=0, strict=True)]
TrialRequestKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class ReopenSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')

    employee_ids: list[EmployeeId] = Field(min_length=1)


class ReopenReason(BaseModel):
    model_config = ConfigDict(extra='forbid')

    employee_id: EmployeeId
    reason: str = Field(min_length=1, max_length=300)


class ReopenRequest(ReopenReason):
    request_key: str = Field(min_length=1, max_length=160)


class ReopenTrialRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    employee_id: EmployeeId


class ReassessSickLeave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    quote_ref: str = Field(pattern=r'^[0-9a-f]{64}$')
    confirm_no_days: bool = Field(strict=True)
    days: list[SickLeaveReviewDayRequest] = Field(max_length=1000)


class AdjustmentChoice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: EmployeeId
    decision: Literal['carry', 'included']


class AdjustmentChoices(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reference: str = Field(pattern=r'^[0-9a-f]{64}$')
    choices: list[AdjustmentChoice]


class ReassessedTrialRequest(ReopenTrialRequest):
    adjustment_review: AdjustmentChoices | None = None
    sick_leave_review: ReassessSickLeave | None = None

    def checked_choices(self, principal):
        if self.adjustment_review is None:
            return None
        if not principal.has_permission('payroll:adjust'):
            raise Forbidden('payroll:adjust')
        return self.adjustment_review.model_dump()

    def checked_submission(self, principal):
        from app.api.auth import ApiError
        from app.services.sick_leave_pay import SickLeavePayConfigError
        review = self.sick_leave_review
        if review is None:
            return None
        if not principal.has_permission('payroll:sick_leave_assess'):
            raise Forbidden('payroll:sick_leave_assess')
        try:
            return dict(quote_ref=review.quote_ref, confirm_no_days=review.confirm_no_days,
                        days=[row.review_values() for row in review.days], actor_id=principal.user_id)
        except SickLeavePayConfigError as exc:
            raise ApiError('PAYROLL_SICK_LEAVE_REVIEW_REQUIRED', str(exc), 409) from None


class SaveReopenTrialRequest(ReassessedTrialRequest):
    calculation_ref: str = Field(pattern=r'^[0-9a-f]{64}$')
    request_key: TrialRequestKey


class LockReopenTrialRequest(ReopenTrialRequest):
    calculation_ref: str = Field(pattern=r'^[0-9a-f]{64}$')
    request_key: TrialRequestKey
    saved_trial_id: EmployeeId


def _revision_view(row):
    return dict(id=row.id, original_detail_id=row.original_detail_id, status=row.review_status,
        reason=row.reason, operator=row.actor_login, created_at=row.created_at,
        cancelled_at=row.cancelled_at, cancel_reason=row.cancel_reason, cancelled_by=row.cancelled_by_login)


@router.get('/{task_id}/reopen/employees')
async def employees(task_id: int, db: DbSession, principal: CurrentPrincipal,
                    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    if not principal.has_permission(REOPEN_PERMISSION):
        raise Forbidden(REOPEN_PERMISSION)
    return await list_payroll_reopen_employees(db, principal, task_id, page=page, page_size=page_size)


@router.post('/{task_id}/reopen/preview')
async def preview(task_id: int, payload: ReopenSelection, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission(REOPEN_PERMISSION):
        raise Forbidden(REOPEN_PERMISSION)
    targets = await preview_payroll_reopen(db, principal, task_id, payload.employee_ids)
    if not targets:
        return {'items': []}
    revisions = await db.scalars(select(PayrollReopenRevision).where(
        PayrollReopenRevision.original_detail_id.in_(row.detail_id for row in targets),
    ).order_by(PayrollReopenRevision.id.desc()))
    histories = {row.detail_id: [] for row in targets}
    for revision in revisions:
        histories[revision.original_detail_id].append(_revision_view(revision))
    from app.services.payroll_relock import can_relock, histories as read_histories
    # 预览与单独读取锁定回执使用相同权限。仅登记重开的人仍可查看办理进度。
    previous = await read_histories(db, task_id, targets) if can_relock(principal) else {}
    return {'items': [dict(employee_id=row.employee_id, detail_id=row.detail_id, status=row.status,
        previous_locks=previous.get(row.employee_id, []),
        can_register=row.eligible and not any(r['status'] == 'pending_review' for r in histories[row.detail_id]),
        revisions=histories[row.detail_id]) for row in targets]}


@router.post('/{task_id}/reopen/revisions', status_code=201)
async def register(task_id: int, payload: ReopenRequest, request: Request, db: DbSession, principal: CurrentPrincipal):
    row = await register_payroll_reopen_revision(db, request, principal, task_id=task_id,
        employee_id=payload.employee_id, request_key=payload.request_key, reason=payload.reason)
    result = _revision_view(row)
    if row.review_status == 'pending_review':
        tax = await check_payroll_reopen_tax(db, row.original_detail_id)
        result['tax_check'] = {'status': tax.status, 'message': tax.reason}
    await db.commit()
    return result


@router.post('/{task_id}/reopen/revisions/{revision_id}/cancel')
async def cancel(task_id: int, revision_id: int, payload: ReopenReason, request: Request,
                 db: DbSession, principal: CurrentPrincipal):
    row = await cancel_payroll_reopen_revision(db, request, principal, task_id=task_id,
        employee_id=payload.employee_id, revision_id=revision_id, reason=payload.reason)
    result = _revision_view(row)
    await db.commit()
    return result


@router.post('/{task_id}/reopen/revisions/{revision_id}/trial/sick-leave')
async def sick_leave_preview(task_id: int, revision_id: int, payload: ReopenTrialRequest, request: Request,
                             db: DbSession, principal: CurrentPrincipal):
    principal, task, original = await locked_reopen_trial_target(db, request, principal,
        task_id=task_id, employee_id=payload.employee_id, revision_id=revision_id, original_records=True)
    if not principal.has_permission('payroll:sick_leave_assess'):
        raise Forbidden('payroll:sick_leave_assess')
    quote = await _calculate_payroll(
        CalculateRequest(period=task.period, scheme_id=task.scheme_id, employee_ids=[original.employee_id]),
        request, db, principal, reopen_original=original, sick_context=ReopenSickReview(revision_id, quote_only=True))
    return dict(employee_id=original.employee_id, period=task.period, original_detail_id=original.id,
                revision_id=revision_id, sick_leave=quote)


@router.post('/{task_id}/reopen/revisions/{revision_id}/trial')
async def trial(task_id: int, revision_id: int, payload: ReassessedTrialRequest, request: Request,
                db: DbSession, principal: CurrentPrincipal):
    from app.services.payroll_reopen_trial_store import reopen_trial_view

    principal, task, original = await locked_reopen_trial_target(db, request, principal,
        task_id=task_id, employee_id=payload.employee_id, revision_id=revision_id, original_records=True)
    snapshot = await _calculate_trial_snapshot(revision_id, task, original, request, db, principal,
            submitted=payload.checked_submission(principal), choices=payload.checked_choices(principal))
    return reopen_trial_view(snapshot, principal)


@router.post('/{task_id}/reopen/revisions/{revision_id}/trial/save', status_code=201)
async def save_trial(task_id: int, revision_id: int, payload: SaveReopenTrialRequest, request: Request,
                     db: DbSession, principal: CurrentPrincipal):
    from app.services.payroll_reopen_trial_store import read_reopen_trial_receipt, save_reopen_trial, saved_trial_view

    principal, task, original = await locked_reopen_trial_target(db, request, principal,
        task_id=task_id, employee_id=payload.employee_id, revision_id=revision_id, original_records=True)
    submitted = payload.checked_submission(principal)
    choices = payload.checked_choices(principal)
    row = await read_reopen_trial_receipt(db, revision_id, principal.user_id, payload.request_key,
                                          calculation_ref=payload.calculation_ref)
    if row is None:
        snapshot = await _calculate_trial_snapshot(revision_id, task, original, request, db, principal, submitted=submitted, choices=choices)
        row = await save_reopen_trial(db, principal, snapshot, payload.calculation_ref, payload.request_key)
    from app.services.payroll_reopen_adjustments import require_matching_choices
    response = saved_trial_view(row, principal)
    require_matching_choices(row.snapshot, choices)
    await db.commit()
    return response


@router.get('/{task_id}/reopen/revisions/{revision_id}/trial/saved')
async def saved_trial(task_id: int, revision_id: int, request: Request, db: DbSession, principal: CurrentPrincipal,
                      employee_id: int = Query(gt=0), request_key: TrialRequestKey | None = None):
    from app.services.payroll_reopen_trial_store import read_reopen_trial, read_reopen_trial_receipt, saved_trial_view

    principal, _, _ = await locked_reopen_trial_target(db, request, principal,
        task_id=task_id, employee_id=employee_id, revision_id=revision_id)
    if request_key is None:
        row = await read_reopen_trial(db, revision_id)
    else:
        row = await read_reopen_trial_receipt(db, revision_id, principal.user_id, request_key)
    return saved_trial_view(row, principal) if row is not None else None


async def _calculate_trial_snapshot(revision_id, task, original, request, db, principal, *, with_result=False, submitted=None, choices=None):
    from app.services.payroll_reopen_original_records import read_payroll_reopen_original_records
    from app.services.payroll_reopen_trial_store import reopen_trial_snapshot

    result = await _calculate_payroll(
        CalculateRequest(period=task.period, scheme_id=task.scheme_id, employee_ids=[original.employee_id]),
        request, db, principal, reopen_original=original, sick_context=ReopenSickReview(revision_id, submitted=submitted),
    )
    original_records = await read_payroll_reopen_original_records(db, original)
    snapshot = reopen_trial_snapshot(revision_id, task, original, result, original_records)
    from app.services.payroll_reopen_adjustments import review_adjustments
    review_adjustments(snapshot, choices)
    return (snapshot, result) if with_result else snapshot


@router.post('/{task_id}/reopen/revisions/{revision_id}/trial/lock')
async def lock_revision(task_id: int, revision_id: int, payload: LockReopenTrialRequest, request: Request,
                        db: DbSession, principal: CurrentPrincipal):
    from app.services.payroll_relock import relock
    result = await relock(db, request, principal, task_id, revision_id, payload, _calculate_trial_snapshot)
    await db.commit()
    return result


@router.get('/{task_id}/reopen/revisions/{revision_id}/trial/lock')
async def lock_receipt(task_id: int, revision_id: int, db: DbSession, principal: CurrentPrincipal,
                       employee_id: int = Query(gt=0)):
    from app.api.deps import NotFound
    from app.services.payroll_relock import histories, require_relock
    require_relock(principal)
    targets = await preview_payroll_reopen(db, principal, task_id, [employee_id])
    if not targets:
        raise NotFound('没有找到可查看的原锁定工资。')
    history = await histories(db, task_id, targets)
    return next((row for row in history[employee_id] if row['revision_id'] == revision_id), None)
