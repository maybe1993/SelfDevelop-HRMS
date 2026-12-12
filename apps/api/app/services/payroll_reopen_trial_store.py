"""留存已经核对的修订草稿，保护原工资及原税务资料。"""

from hmac import compare_digest

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.auth import ApiError
from app.models.payroll_reopen_trial import PayrollReopenTrial
from app.services.annual_payment_ledger import signed
from app.services.field_visibility import field_mode


def reopen_trial_snapshot(revision_id, task, original, result, original_records):
    def amounts(row):
        return {key: str(getattr(row, key)) for key in ('gross_pay', 'tax', 'net_pay', 'si_employee', 'hf_employee')}

    def balances(values):
        return {key: str(value) for key, value in values.items()}

    tax_ledger = result.tax_projection.current_ledger
    summary = dict(employee_id=original.employee_id, period=original.period, original_detail_id=original.id,
        original=amounts(original), proposed=amounts(result.summary), net_difference=str(result.net_difference),
        later_tax_review_required=len(result.tax_projection.months) > 1,
        items=[dict(name=item.name, amount=str(item.amount), item_type=item.item_type)
               for item in result.summary.items])
    return dict(policy='payroll-reopen-trial-v1', revision_id=revision_id, task_id=task.id, scheme_id=task.scheme_id,
        summary=summary, original_rule_snapshot=task.rule_snapshot, original_tax_snapshot=original.tax_snapshot,
        original_records=original_records,
        calculation=result.calculation_basis, draft_tax_snapshot=result.draft.tax_snapshot,
        insurance_basis=result.draft.insurance_basis, attendance_period_basis=result.draft.attendance_period_basis,
        salary_rate_basis=result.draft.salary_rate_basis,
        attendance_snapshot=result.draft.attendance_snapshot, absence_basis=result.draft.absence_payroll_basis,
        current_tax_ledger=dict(id=tax_ledger.id, version=tax_ledger.version, months_paid=tax_ledger.months_paid,
                                basis=tax_ledger.basis, balances=balances(tax_ledger.values)),
        sealed_tax_year=list(result.tax_projection.sealed_year_entries),
        projected_tax_months=[dict(original_detail_id=month.original_detail_id, period=month.period,
            original_tax=str(month.original_tax), projected_tax=str(month.projected_tax),
            original_tax_ref=month.original_tax_ref, original_opening=balances(month.original_opening),
            original_after=balances(month.original_after), projected_opening=balances(month.projected_opening),
            projected_after=balances(month.projected_after))
            for month in result.tax_projection.months],
        projected_tax_balances=balances(result.tax_projection.final_balances))


def reopen_trial_view(snapshot, principal):
    response = dict(status='trial_review', revision_id=snapshot['revision_id'],
        calculation_ref=signed(snapshot), saved_trial=None, **snapshot['summary'])
    review = snapshot.get('adjustment_review')
    if review is not None:
        response['adjustment_review'] = (review if principal.has_permission('payroll:adjust')
                                         else dict(review, rows=[]))
    original = snapshot.get('original_records')
    if original is not None:
        issued = [row for row in original['payslip_issues'] if row['issued_at'] is not None]
        can_read_exports = (principal.has_permission('payroll:bank_export')
                            and field_mode(principal, 'employee:view_bank', 'payroll') == 'visible')
        response['original_evidence'] = dict(
            adjustment_count=len(original['adjustments']), payslip_issued=bool(issued),
            payslip_acknowledged=any(row['acknowledged'] for row in issued),
            bank_export_count=len(original['bank_export_lines']) if can_read_exports else None,
            payment_status='unconfirmed',
        )
    return response


def saved_trial_view(row, principal):
    snapshot = row.snapshot
    if (not isinstance(snapshot, dict) or snapshot.get('revision_id') != row.revision_id
            or not compare_digest(signed(snapshot), row.calculation_ref)):
        raise ApiError('PAYROLL_REOPEN_SAVED_TRIAL_NEEDS_REVIEW', '已保存的修订草稿需要核对，请重新试算。', 409)
    return {**reopen_trial_view(snapshot, principal),
            'saved_trial': dict(id=row.id, operator=row.actor_login, created_at=row.created_at)}


async def read_reopen_trial(db, revision_id):
    stmt = select(PayrollReopenTrial).where(PayrollReopenTrial.revision_id == revision_id)
    return await db.scalar(stmt.order_by(PayrollReopenTrial.id.desc()).limit(1))


async def read_reopen_trial_receipt(db, revision_id, actor_user_id, request_key, calculation_ref=None):
    row = await db.scalar(select(PayrollReopenTrial).where(
        PayrollReopenTrial.revision_id == revision_id, PayrollReopenTrial.actor_user_id == actor_user_id,
        PayrollReopenTrial.request_key == request_key))
    if row is not None and calculation_ref is not None and not compare_digest(row.calculation_ref, calculation_ref):
        raise ApiError('PAYROLL_REOPEN_TRIAL_REQUEST_CHANGED', '这次保存对应另一份试算，请重新读取办理进度。', 409)
    return row


async def save_reopen_trial(db, principal, snapshot, calculation_ref, request_key):
    if not compare_digest(signed(snapshot), calculation_ref):
        raise ApiError('PAYROLL_REOPEN_TRIAL_CHANGED', '工资依据已变化，请重新试算并核对结果后再保存。', 409)
    revision_id = snapshot['revision_id']
    stmt = insert(PayrollReopenTrial).values(revision_id=revision_id, calculation_ref=calculation_ref,
        snapshot=snapshot, actor_user_id=principal.user_id, actor_login=principal.username, request_key=request_key)
    row = await db.scalar(stmt.on_conflict_do_nothing(
        constraint='uq_payroll_reopen_trial_actor_request').returning(PayrollReopenTrial))
    if row is None:
        row = await read_reopen_trial_receipt(db, revision_id, principal.user_id, request_key, calculation_ref)
    return row
