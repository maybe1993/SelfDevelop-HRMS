"""按原工资顺序延续待扣明细；不采用网页余额，也不重写原工资。"""
from copy import deepcopy
from decimal import Decimal
from app.services.annual_balance_review import initial_state, append_event, revision
from app.services.annual_deduction_components import checked_component
from app.services.annual_payment_projection import AnnualPaymentError


def values(row):
    return dict(employee_id=row.employee_id, anchor_id=row.anchor_id, version=row.version,
                request_key=row.request_key, receipt_key=row.receipt_key,
                effective_period=row.effective_period, event=row.event, created_by=row.created_by)


def _money(value):
    if not isinstance(value, str):
        raise AnnualPaymentError('原工资扣回金额不完整，请先核对')
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal('.01')):
            raise ValueError()
    except (ValueError, ArithmeticError):
        raise AnnualPaymentError('原工资扣回金额不完整，请先核对') from None
    return amount


def _outstanding(state):
    balances = {r['source_id']: r for r in state['balances']}
    return [{**r, 'amount': balances[r['source_id']]['remaining']} for r in state['sources']
            if Decimal(balances[r['source_id']]['remaining']) > 0]


def replay(employee_id, anchor, events, previous=None):
    """调用方先核对工资签名和采用顺序，再延续逐项余额与累计处理数。"""
    source = anchor.basis.get('sources', {})
    if source.get('kind') != 'annual-payroll-live-v1' or not isinstance(source.get('allocation'), dict):
        raise AnnualPaymentError('原工资没有可核对的待扣明细，请先核对原工资')
    allocation = source['allocation']
    if not isinstance(allocation.get('applied'), list) or not isinstance(allocation.get('outstanding'), list):
        raise AnnualPaymentError('原工资缺少逐项扣回记录，请先核对原工资')
    state = deepcopy(previous) if previous is not None else initial_state(employee_id, [], requires_hr_review=True)
    if state['employee_id'] != employee_id:
        raise AnnualPaymentError('原待扣明细的员工不一致，请重新核对')
    sources = {r['source_id']: r for r in state['sources']}
    balances = {r['source_id']: r for r in state['balances']}
    pending_before = {sid for sid, row in balances.items() if Decimal(row['remaining']) > 0}
    seen = set(); total = Decimal(0)
    for entry in allocation['applied']:
        if not isinstance(entry, dict) or set(entry) != {'source', 'applied'}:
            raise AnnualPaymentError('原工资逐项扣回记录不完整，请先核对')
        original = checked_component(entry['source']); sid = original['source_id']
        paid = _money(entry['applied']); amount = Decimal(original['amount'])
        if sid in seen or paid > amount or original['period'] > anchor.period:
            raise AnnualPaymentError('原工资扣回来源重复或金额不符，请先核对')
        seen.add(sid); total += paid
        if sid in sources:
            if ({k: v for k, v in original.items() if k != 'amount'} != {k: v for k, v in sources[sid].items() if k != 'amount'}
                    or amount != Decimal(balances[sid]['remaining'])):
                raise AnnualPaymentError('前后工资的原待扣来源或余额不一致，请先核对')
            row = balances[sid]
            row['remaining'] = format(amount - paid, '.2f')
            row['recoverable'] = format(max(Decimal(0), Decimal(row['recoverable']) - paid), '.2f')
            row['payroll_collected'] = format(Decimal(row['payroll_collected']) + paid, '.2f')
        else:
            if original['period'] < anchor.period and previous is not None:
                raise AnnualPaymentError('后续工资出现无法接续的旧待扣来源，请先核对')
            # 本期直接扣掉的部分不是公司垫付，不计入待扣款的后续扣回数。
            # 期初旧待扣则保留原金额和本期已扣回数。
            opening = original['period'] < anchor.period
            deferred = amount if opening else amount - paid
            if deferred > 0:
                added = initial_state(employee_id, [{**original, 'amount': format(deferred, '.2f')}], requires_hr_review=True)
                item = added['balances'][0]
                if opening:
                    item['remaining'] = format(amount - paid, '.2f')
                    item['payroll_collected'] = format(paid, '.2f')
                state['sources'].extend(added['sources']); state['balances'].append(item)
                sources[sid] = added['sources'][0]; balances[sid] = item
    if not pending_before <= seen:
        raise AnnualPaymentError('后续工资遗漏原待扣来源，请先核对')
    expected = {r['source_id']: r for r in _outstanding(state)}
    actual = [checked_component(r) for r in allocation['outstanding']]
    if (len({r['source_id'] for r in actual}) != len(actual) or {r['source_id']: r for r in actual} != expected
            or _money(allocation.get('applied_total')) != total
            or total != anchor.applied_deductions
            or _money(allocation.get('carry_total')) != sum((Decimal(r['amount']) for r in actual), Decimal(0))
            or Decimal(allocation['carry_total']) != anchor.carry_balance):
        raise AnnualPaymentError('原工资扣回合计或剩余明细无法核对，请先核对')
    for row in events:
        state = append_event(state, row.event, expected_revision=revision(state))
    return state, _outstanding(state)
