"""核实最新草稿后按人重新锁定，保留原工资和原发放记录。"""
from datetime import datetime, timezone
from hmac import compare_digest

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.api.auth import ApiError
from app.api.deps import Forbidden, NotFound
from app.models.payroll import (PayrollCurrentDetail, PayrollDetail, PayrollDetailItem,
                                PayrollTask, SalaryScheme, TaxLedger)
from app.models.payroll_reopen import PayrollReopenRevision as Revision
from app.models.payroll_reopen_trial import PayrollReopenTrial as Trial
from app.services.annual_payment_ledger import signed
from app.services.payroll_attendance_periods import attendance_windows
from app.services.payroll_contribution_basis import review_message
from app.services.payroll_employment import detail_status
from app.services.payroll_inputs import period_bounds
from app.services.payroll_reopen import _locked_target
from app.services.payroll_reopen_trial_store import read_reopen_trial
from app.services.payroll_tax_generation_replay import apply_tax_generation, replay_tax_at_position
from app.services.payroll_tax_settlement import TaxSettlementError
from app.services.secondment_payroll import require_reconciled_payroll


def changed(message='工资资料或最新草稿已变化，请重新试算并核对。'):
    return ApiError('PAYROLL_RELOCK_CHANGED', message, 409)


RELOCK_PERMISSIONS = ('payroll:calculate', 'payroll:lock', 'payroll:reopen')


def can_relock(principal):
    return all(principal.has_permission(permission) for permission in RELOCK_PERMISSIONS)


def require_relock(principal):
    for permission in RELOCK_PERMISSIONS:
        if not principal.has_permission(permission):
            raise Forbidden(permission)


def receipt(revision, trial, original):
    if (not trial or trial.revision_id != revision.id or trial.id != revision.saved_trial_id
            or not compare_digest(signed(trial.snapshot), trial.calculation_ref)
            or trial.snapshot['task_id'] != original.task_id
            or trial.snapshot['summary']['original_detail_id'] != original.id
            or trial.snapshot['summary']['employee_id'] != original.employee_id
            or trial.snapshot['summary']['period'] != original.period):
        raise changed('无法核对原工资和重新锁定记录，请联系薪资专员。')
    return dict(status='locked', revision_id=revision.id, original_detail_id=original.id,
        replacement_detail_id=revision.replacement_detail_id, employee_id=original.employee_id,
        period=original.period, saved_trial_id=trial.id, calculation_ref=trial.calculation_ref,
        net_difference=trial.snapshot['summary']['net_difference'], payment_status='unconfirmed',
        locked_by=revision.locked_by_login, locked_at=revision.locked_at)


async def histories(db, task_id, targets):
    """沿当前明细回溯，每笔须属于同一批次及员工。人员范围已由当前明细查询核实。"""
    ids = {item.employee_id: item.detail_id for item in targets}
    rows = (await db.execute(select(Revision, Trial, PayrollDetail)
        .join_from(Revision, PayrollDetail, PayrollDetail.id == Revision.original_detail_id)
        .outerjoin(Trial, Trial.id == Revision.saved_trial_id)
        .where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id.in_(ids.keys()),
               Revision.review_status == 'locked').order_by(Revision.revision_no.desc()))).all()
    history = {eid: [] for eid in ids}
    for revision, trial, original in rows:
        eid = original.employee_id
        if ids[eid] != revision.replacement_detail_id or original.revision_no + 1 != revision.revision_no:
            raise changed('当前工资与修订记录未能对应，请联系薪资专员。')
        history[eid].append(receipt(revision, trial, original))
        ids[eid] = original.id
    return {eid: list(reversed(items)) for eid, items in history.items()}


async def relock(db, request, principal, task_id, revision_id, payload, calculate):
    require_relock(principal)
    principal, target = await _locked_target(db, request, principal, task_id, payload.employee_id,
                                              original_records=True)
    require_relock(principal)
    row = (await db.execute(select(Revision, PayrollDetail)
        .join_from(Revision, PayrollDetail, PayrollDetail.id == Revision.original_detail_id)
        .where(Revision.id == revision_id, PayrollDetail.employee_id == payload.employee_id,
               PayrollDetail.task_id == task_id).with_for_update(of=Revision)
        .execution_options(populate_existing=True))).one_or_none()
    if row is None:
        raise NotFound('没有找到可办理的工资修订。')
    revision, original = row
    if revision.review_status == 'locked':
        saved = await db.get(Trial, revision.saved_trial_id)
        result = receipt(revision, saved, original)
        if (revision.locked_by_user_id, revision.lock_request_key, saved.id, saved.calculation_ref) != (
                principal.user_id, payload.request_key, payload.saved_trial_id, payload.calculation_ref):
            raise changed('这份工资已经重新锁定，请读取办理结果。')
        return result
    if target.status == 'annual_used_later':
        raise changed('后续月份已采用这笔年度工资，请先核对后续发放和余额。')
    if not target.eligible:
        raise changed('这名员工的工资重开条件已变化，请先核对下月工资是否已经开始试算。')
    if (revision.review_status != 'pending_review' or original.id != target.detail_id
            or revision.revision_no != original.revision_no + 1):
        raise changed()
    latest = await read_reopen_trial(db, revision_id)
    if (latest is None or latest.id != payload.saved_trial_id
            or not compare_digest(latest.calculation_ref, payload.calculation_ref)
            or not compare_digest(signed(latest.snapshot), latest.calculation_ref)):
        raise changed()
    task = await db.get(PayrollTask, task_id, populate_existing=True)
    from app.services.payroll_reopen_adjustments import carry_adjustments, stored_choices
    choices = stored_choices(latest.snapshot)
    if (latest.snapshot.get('original_records') or {}).get('adjustments') and not choices:
        raise changed('请由薪资专员逐笔确认原工资的补发和扣回，再保存草稿并重新锁定。')
    assessed = latest.snapshot['calculation'].get('sick_leave')
    submitted = assessed['submitted'] if assessed else None
    snapshot, result = await calculate(revision_id, task, original, request, db, principal,
                                       with_result=True, submitted=submitted, choices=choices)
    if not compare_digest(signed(snapshot), latest.calculation_ref):
        raise changed()
    draft = result.draft
    start, end = period_bounds(task.period)
    windows = await attendance_windows(db, [draft.employee_id], task.period)
    scheme = await db.get(SalaryScheme, task.scheme_id, populate_existing=True)
    message = await detail_status(db, draft, start, end, windows[draft.employee_id], scheme=scheme, calendar_cache={})
    message = message or await review_message(db, task, [draft], end)
    if message:
        raise changed(message)
    now = datetime.now(timezone.utc)
    draft.revision_no, draft.status, draft.locked_at = revision.revision_no, 'locked', now
    try:
        db.add(draft)
        await db.flush()
        from app.services.payroll_reopen_sick_leave import adopt
        await adopt(db, result, latest)
        carry_adjustments(db, draft, snapshot)
        db.add_all([PayrollDetailItem(detail_id=draft.id, item_code=item.code, item_name=item.name,
            amount=item.amount, item_type=item.item_type, formula_used=item.formula, rule_version=scheme.version)
            for item in result.summary.items])
        await db.flush()
        await require_reconciled_payroll(db, [draft], windows)
        from app.services.comprehensive_hours_payroll import transfer_relocked_hours
        from app.services.payroll_calc import PayrollRuleError
        try:
            await transfer_relocked_hours(db, original, draft)
        except PayrollRuleError as exc:
            raise changed(str(exc)) from None
        projection = result.tax_projection
        ledger = await db.scalar(select(TaxLedger).where(TaxLedger.id == projection.current_ledger.id,
            TaxLedger.employee_id == draft.employee_id, TaxLedger.tax_year == int(task.period[:4]),
            TaxLedger.version == projection.current_ledger.version).with_for_update().execution_options(populate_existing=True))
        if ledger is None:
            raise changed()
        entries = await replay_tax_at_position(db, projection.sealed_year_entries, draft, replaced_detail_id=original.id)
        if _ending_balances(entries) != projection.final_balances:
            raise changed('后续月份的个税累计有变化，请重新核对。')
        await apply_tax_generation(db, ledger, entries, cause_detail_id=draft.id, cause_revision_id=revision.id)
        moved = await db.scalar(update(PayrollCurrentDetail).where(
            PayrollCurrentDetail.task_id == task_id, PayrollCurrentDetail.employee_id == draft.employee_id,
            PayrollCurrentDetail.detail_id == original.id).values(detail_id=draft.id)
            .returning(PayrollCurrentDetail.detail_id))
        if moved != draft.id:
            raise changed()
        revision.review_status, revision.replacement_detail_id = 'locked', draft.id
        revision.saved_trial_id, revision.lock_request_key = latest.id, payload.request_key
        revision.locked_at, revision.locked_by_login, revision.locked_by_user_id = now, principal.username, principal.user_id
        await db.flush()
        return receipt(revision, latest, original)
    except TaxSettlementError as exc:
        raise changed(str(exc)) from None
    except IntegrityError:
        await db.rollback()
        raise changed('本次锁定记录与已有记录冲突，请重新读取办理进度。') from None


def _ending_balances(entries):
    from app.services.payroll_reopen_tax import _balances
    return _balances(entries[-1]['after'])
