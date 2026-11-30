"""核定记录重放；由原工资来源重建余额，不采用网页传来的余额。"""
from decimal import Decimal
from app.services.annual_balance_review import initial_state, append_event, revision
from app.services.annual_payment_projection import AnnualPaymentError


def values(row):
    return dict(employee_id=row.employee_id, anchor_id=row.anchor_id, version=row.version,
                request_key=row.request_key, receipt_key=row.receipt_key,
                effective_period=row.effective_period, event=row.event, created_by=row.created_by)


def replay(employee_id, anchor, events):
    source = anchor.basis.get('sources', {})
    if source.get('kind') != 'annual-payroll-live-v1' or not isinstance(source.get('allocation'), dict):
        raise AnnualPaymentError('原工资没有可核对的待扣明细，请先核对原工资')
    state = initial_state(employee_id, source['allocation']['outstanding'], requires_hr_review=True)
    for row in events:
        state = append_event(state, row.event, expected_revision=revision(state))
    balances = {r['source_id']: r for r in state['balances']}
    outstanding = [{**r, 'amount': balances[r['source_id']]['remaining']} for r in state['sources']
                   if Decimal(balances[r['source_id']]['remaining']) > 0]
    return state, outstanding
