"""留存已经核对的修订草稿，保护原工资及原税务资料。"""

from hmac import compare_digest

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.auth import ApiError
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.services.annual_payment_ledger import signed


def reopen_trial_snapshot(revision_id, task, original, result):
    def amounts(row):
        return {key: str(getattr(row, key)) for key in ('gross_pay', 'tax', 'net_pay', 'si_employee', 'hf_employee')}

    summary = dict(employee_id=original.employee_id, period=original.period, original_detail_id=original.id,
        original=amounts(original), proposed=amounts(result.summary), net_difference=str(result.net_difference),
        later_tax_review_required=len(result.tax_projection.months) > 1,
        items=[dict(name=item.name, amount=str(item.amount), item_type=item.item_type)
               for item in result.summary.items])
    return dict(policy='payroll-reopen-trial-v1', revision_id=revision_id, task_id=task.id, scheme_id=task.scheme_id,
        summary=summary, original_rule_snapshot=task.rule_snapshot, original_tax_snapshot=original.tax_snapshot,
        calculation=result.calculation_basis, draft_tax_snapshot=result.draft.tax_snapshot,
        attendance_snapshot=result.draft.attendance_snapshot, absence_basis=result.draft.absence_payroll_basis,
        projected_tax_months=[dict(original_detail_id=month.original_detail_id, period=month.period,
            original_tax=str(month.original_tax), projected_tax=str(month.projected_tax))
            for month in result.tax_projection.months],
        projected_tax_balances={key: str(value) for key, value in result.tax_projection.final_balances.items()})


def reopen_trial_view(snapshot):
    return dict(status='trial_review', revision_id=snapshot['revision_id'],
        calculation_ref=signed(snapshot), saved_trial=None, **snapshot['summary'])


def saved_trial_view(row):
    snapshot = row.snapshot
    if (not isinstance(snapshot, dict) or snapshot.get('revision_id') != row.revision_id
            or not compare_digest(signed(snapshot), row.calculation_ref)):
        raise ApiError('PAYROLL_REOPEN_SAVED_TRIAL_NEEDS_REVIEW', '已保存的修订草稿需要核对，请重新试算。', 409)
    return {**reopen_trial_view(snapshot), 'saved_trial': dict(id=row.id, operator=row.actor_login, created_at=row.created_at)}


async def read_reopen_trial(db, revision_id, calculation_ref=None):
    stmt = select(PayrollReopenTrial).where(PayrollReopenTrial.revision_id == revision_id)
    if calculation_ref is not None:
        stmt = stmt.where(PayrollReopenTrial.calculation_ref == calculation_ref)
    return await db.scalar(stmt.order_by(PayrollReopenTrial.id.desc()).limit(1))


async def save_reopen_trial(db, principal, snapshot, calculation_ref):
    if not compare_digest(signed(snapshot), calculation_ref):
        raise ApiError('PAYROLL_REOPEN_TRIAL_CHANGED', '工资依据已变化，请重新试算并核对结果后再保存。', 409)
    revision_id = snapshot['revision_id']
    stmt = insert(PayrollReopenTrial).values(revision_id=revision_id, calculation_ref=calculation_ref,
        snapshot=snapshot, actor_user_id=principal.user_id, actor_login=principal.username)
    row = await db.scalar(stmt.on_conflict_do_nothing(
        index_elements=[PayrollReopenTrial.revision_id, PayrollReopenTrial.calculation_ref]).returning(PayrollReopenTrial))
    if row is None:
        row = await read_reopen_trial(db, revision_id, calculation_ref)
    return row
