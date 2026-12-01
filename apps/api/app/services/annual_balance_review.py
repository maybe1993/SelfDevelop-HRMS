"""待扣款核定、减免及实际归还的余额核对；不改原工资或缴费记录。"""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from app.services.annual_deduction_components import checked_component
from app.services.annual_payment_projection import AnnualPaymentError


def amount(value):
    if not isinstance(value, str):
        raise AnnualPaymentError('请填写核对到分的金额')
    try:
        result = Decimal(value)
        if not result.is_finite() or result <= 0 or result >= Decimal('10000000000000000') or result != result.quantize(Decimal('.01')):
            raise ValueError()
    except (ValueError, ArithmeticError):
        raise AnnualPaymentError('金额须大于0，并核对到分') from None
    return result


def revision(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def initial_state(employee_id, outstanding, *, requires_hr_review):
    if type(employee_id) is not int or employee_id <= 0 or type(requires_hr_review) is not bool or not isinstance(outstanding, list):
        raise AnnualPaymentError('员工或待扣款资料不完整，请重新读取')
    sources = [checked_component(r) for r in outstanding]
    if len({r['source_id'] for r in sources}) != len(sources):
        raise AnnualPaymentError('同一待扣款来源重复，请先核对原工资')
    return dict(employee_id=employee_id, sources=sources, requires_hr_review=requires_hr_review,
                events=[], balances=[dict(source_id=r['source_id'], remaining=r['amount'],
                    recoverable='0.00' if requires_hr_review else r['amount'], waived='0.00', received='0.00', payroll_collected='0.00') for r in sources])


def append_event(state, event, *, expected_revision):
    """一次核定一项来源；真实接口还须验证办理人、范围、登录、凭据及处理月份。"""
    if not isinstance(state, dict) or not isinstance(event, dict):
        raise AnnualPaymentError('核定内容不完整，请重新读取')
    required = {'id', 'source_id', 'action', 'amount', 'reason', 'reference'}
    if set(event) != required or any(not isinstance(event[k], str) for k in required):
        raise AnnualPaymentError('请完整填写核定项目、金额、原因和归还凭据')
    if not event['id'].strip() or len(event['id']) > 128 or not event['reason'].strip() or len(event['reason']) > 500 or len(event['reference']) > 200:
        raise AnnualPaymentError('核定编号或原因不完整')
    action = event['action']
    if action not in {'recover', 'waive', 'receipt', 'payroll_repayment'}:
        raise AnnualPaymentError('请选择核定收回、减免、实际归还或工资扣回')
    value = amount(event['amount'])
    normalized = {**event, 'amount': format(value, '.2f'), 'reason': event['reason'].strip(), 'reference': event['reference'].strip()}
    # 相同请求的重试不再次处理；同编号不同内容不能冒充重试。
    previous = next((e for e in state['events'] if e['id'] == event['id']), None)
    if previous is not None:
        if previous != normalized:
            raise AnnualPaymentError('这次处理编号已经使用，请重新读取核对')
        return deepcopy(state)
    if expected_revision != revision(state):
        raise AnnualPaymentError('待扣余额已经变化，请重新读取后核定')
    row = next((r for r in state['balances'] if r['source_id'] == event['source_id']), None)
    if row is None:
        raise AnnualPaymentError('原待扣项目不存在，不能改作其他项目')
    remaining, recoverable = Decimal(row['remaining']), Decimal(row['recoverable'])
    if action == 'recover':
        if value > remaining - recoverable:
            raise AnnualPaymentError('核定收回金额超过尚未核定的余额')
    elif value > remaining:
        raise AnnualPaymentError('处理金额超过剩余待扣款，不能重复处理')
    if action in {'receipt', 'payroll_repayment'}:
        if not normalized['reference']:
            raise AnnualPaymentError('请填写实际归还凭据或已锁定工资的扣回依据')
        if value > recoverable:
            raise AnnualPaymentError('这部分尚未核定收回，请先由HR核定')
        # 同一凭据只采用一次，不能换处理编号重复登记同一笔收款。
        if any(e['action'] in {'receipt', 'payroll_repayment'} and e['reference'] == normalized['reference'] for e in state['events']):
            raise AnnualPaymentError('这份归还凭据已采用，不能重复减少余额')
    result = deepcopy(state)
    target = next(r for r in result['balances'] if r['source_id'] == event['source_id'])
    if action == 'recover':
        recoverable += value
    else:
        remaining -= value
        recoverable = min(recoverable, remaining) if action == 'waive' else recoverable - value
        key = {'waive': 'waived', 'receipt': 'received', 'payroll_repayment': 'payroll_collected'}[action]
        target[key] = format(Decimal(target[key]) + value, '.2f')
    target['remaining'], target['recoverable'] = format(remaining, '.2f'), format(recoverable, '.2f')
    result['events'].append(normalized)
    return result
