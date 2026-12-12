"""逐笔核对重开前的实发调整。实际付款由薪资专员另行核对。"""
from decimal import Decimal
from hmac import compare_digest

from app.api.auth import ApiError
from app.models.payroll import PayrollAdjustment
from app.services.annual_payment_ledger import signed


def changed():
    return ApiError('PAYROLL_REOPEN_ADJUSTMENTS_CHANGED',
                    '请重新试算，逐笔确认原工资的补发或扣回是否已计入新版。', 409)


def review_adjustments(snapshot, submitted):
    """先按本次工资、原记录和病假核定生成核对编号，再把选择写入签名草稿。"""
    original = snapshot['original_records']['adjustments']
    if not original:
        if submitted is not None:
            raise changed()
        return
    reference = signed(snapshot)
    totals = snapshot['summary']
    before = Decimal(totals['original']['net_pay']) + sum(Decimal(row['amount']) for row in original)
    proposed = None
    selected = {}
    if submitted is not None:
        choices = submitted['choices']
        selected = {row['id']: row['decision'] for row in choices}
        if (not compare_digest(reference, submitted['reference']) or len(choices) != len(selected)
                or set(selected) != {row['id'] for row in original}
                or not set(selected.values()).issubset({'carry', 'included'})):
            raise changed()
        proposed = Decimal(totals['proposed']['net_pay']) + sum(
            Decimal(row['amount']) for row in original if selected[row['id']] == 'carry')
        totals['net_difference'] = str(proposed - before)
    snapshot['adjustment_review'] = dict(
        reference=reference, complete=submitted is not None, original_final_net=str(before),
        proposed_final_net=str(proposed) if proposed is not None else None,
        rows=[dict(id=row['id'], adjust_type=row['adjust_type'], amount=row['amount'], reason=row['reason'],
                   decision=selected.get(row['id'])) for row in original],
    )


def stored_choices(snapshot):
    review = snapshot.get('adjustment_review')
    if not review or not review['complete']:
        return None
    return dict(reference=review['reference'],
                choices=[dict(id=row['id'], decision=row['decision']) for row in review['rows']])


def require_matching_choices(snapshot, submitted):
    stored = stored_choices(snapshot)
    if submitted is not None:
        submitted = dict(submitted, choices=sorted(submitted['choices'], key=lambda row: row['id']))
    if stored != submitted:
        raise changed()


def carry_adjustments(db, draft, snapshot):
    """只在新工资生效时带入选中的实发差额，不再计入应发、个税或原先的收款记录。"""
    rows = snapshot.get('adjustment_review', {}).get('rows', [])
    for row in rows:
        if row['decision'] == 'carry':
            db.add(PayrollAdjustment(detail_id=draft.id, adjust_type=row['adjust_type'],
                amount=Decimal(row['amount']), tax_effect=Decimal(0), reason=row['reason'], status='pending'))
            draft.status = 'adjusted'
