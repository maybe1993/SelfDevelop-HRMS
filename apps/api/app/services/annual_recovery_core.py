"""年度多发款登记与收回的独立余额规则；调用方须核对原工资及角色权限。"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from app.services.annual_payment_projection import AnnualPaymentError

MAX_MONEY = Decimal('999999999999.99')
REGISTRATION_FIELDS = {'id', 'employee_id', 'year', 'source_revision', 'annual_entitlement', 'annual_paid',
                       'gross_overpayment', 'receivable_amount', 'locked_through', 'effective_period',
                       'reason', 'verification_basis', 'original_period', 'source_id', 'source_overpayment'}
EVENT_FIELDS = {'id', 'action', 'amount', 'period', 'reason', 'reference'}


def money(value, label, *, positive=False):
    if not isinstance(value, (str, Decimal)) or isinstance(value, bool):
        raise AnnualPaymentError(f'{label}须填写核对到分的金额')
    if isinstance(value, str) and not re.fullmatch(r'\d+(?:\.\d{1,2})?', value):
        raise AnnualPaymentError(f'{label}须填写核对到分的金额')
    try:
        result = Decimal(value)
        if not result.is_finite() or result < 0 or result > MAX_MONEY or result != result.quantize(Decimal('.01')):
            raise ValueError()
    except (ValueError, InvalidOperation):
        raise AnnualPaymentError(f'{label}须填写核对到分的金额') from None
    if positive and result == 0:
        raise AnnualPaymentError(f'{label}须大于0')
    return result


def _text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit or value.strip() == '***':
        raise AnnualPaymentError(f'请完整填写{label}')
    return value.strip()


def _period(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:19|[2-9]\d)\d{2}-(?:0[1-9]|1[0-2])', value) or int(value[:4]) > 9998:
        raise AnnualPaymentError('请选择有效的处理月份')
    return value


def _source(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise AnnualPaymentError('原工资和任职依据未读完整，请重新核对')
    return value


def candidate(employee_id, year, annual_entitlement, annual_paid, source_revision, *, source_id, source_overpayment, original_period):
    """调用方从已核对的原工资与任职档案提供金额，不接受网页反推的已发数。"""
    if type(employee_id) is not int or employee_id <= 0 or type(year) is not int or not 1900 <= year <= 9998:
        raise AnnualPaymentError('员工或年度无效，请重新选择')
    earned = money(annual_entitlement, '年度应发'); paid = money(annual_paid, '原年度已发')
    excess = max(Decimal(0), paid - earned)
    source_excess = money(source_overpayment, '原月份多发金额', positive=True)
    if source_excess > excess or int(_period(original_period)[:4]) != year:
        raise AnnualPaymentError('原月份多发金额与年度合计不一致，请核对原工资')
    return dict(employee_id=employee_id, year=year, annual_entitlement=format(earned, '.2f'),
                annual_paid=format(paid, '.2f'), gross_overpayment=format(excess, '.2f'),
                source_revision=_source(source_revision), source_id=_text(source_id, '原工资来源', 128),
                source_overpayment=format(source_excess, '.2f'), original_period=original_period)


def _registration(value):
    if not isinstance(value, dict) or set(value) != REGISTRATION_FIELDS:
        raise AnnualPaymentError('年度收回登记不完整，请重新读取')
    expected = candidate(value['employee_id'], value['year'], value['annual_entitlement'], value['annual_paid'], value['source_revision'],
        source_id=value['source_id'], source_overpayment=value['source_overpayment'], original_period=value['original_period'])
    if value['gross_overpayment'] != expected['gross_overpayment']:
        raise AnnualPaymentError('原年度应发、已发与多发金额不一致，请重新核对')
    due = money(value['receivable_amount'], '核定需收回金额')
    if due > money(value['source_overpayment'], '原月份多发金额'):
        raise AnnualPaymentError('核定需收回金额超过原多发金额，税费差额请分别核对')
    if _period(value['effective_period']) <= _period(value['locked_through']):
        raise AnnualPaymentError('处理月份须晚于已锁定或已确认的原工资月份')
    original = _period(value['original_period'])
    if int(original[:4]) != expected['year'] or original > value['locked_through']:
        raise AnnualPaymentError('原多发月份须属于所选年度，并有已锁定工资依据')
    return dict(expected, id=_text(value['id'], '登记编号', 128), receivable_amount=format(due, '.2f'),
                original_period=original, locked_through=value['locked_through'], effective_period=value['effective_period'],
                reason=_text(value['reason'], '登记原因', 500),
                verification_basis=_text(value['verification_basis'], '金额核对依据', 500))


def register(value, *, expected_source_revision, receivable_amount, locked_through, effective_period,
             request_key, reason, verification_basis):
    if not isinstance(value, dict) or set(value) != {'employee_id', 'year', 'annual_entitlement', 'annual_paid', 'gross_overpayment', 'source_revision',
                                                  'source_id', 'source_overpayment', 'original_period'}:
        raise AnnualPaymentError('原年度多发依据未读完整，请重新读取')
    if _source(expected_source_revision) != _source(value['source_revision']):
        raise AnnualPaymentError('原工资或任职依据已经变化，请重新核对后登记')
    entry = _registration(dict(value, id=request_key, receivable_amount=receivable_amount,
                               locked_through=locked_through, effective_period=effective_period,
                               reason=reason, verification_basis=verification_basis))
    return replay(entry, [])


def revision(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _event(value):
    if not isinstance(value, dict) or set(value) != EVENT_FIELDS or value.get('action') not in {'receipt', 'payroll_repayment', 'cancel'}:
        raise AnnualPaymentError('收回记录不完整，请重新核对')
    action = value['action']; amount = money(value['amount'], '本次收回金额', positive=action == 'receipt')
    if action == 'cancel' and amount != 0:
        raise AnnualPaymentError('作废登记不能冒充实际收款')
    if action == 'cancel' and value['reference'] != '':
        raise AnnualPaymentError('作废登记不登记收款凭据，原记录保留')
    return dict(id=_text(value['id'], '处理编号', 128), action=action, amount=format(amount, '.2f'),
                period=_period(value['period']), reason=_text(value['reason'], '处理原因', 500),
                reference=_text(value['reference'], '归还凭据或工资依据', 200) if action != 'cancel' else '')


def _apply(state, event):
    if state['status'] == 'cancelled':
        raise AnnualPaymentError('这份登记已作废，请重新核对，不能继续收回')
    earliest = state['events'][-1]['period'] if state['events'] else state['registration']['effective_period']
    if event['period'] < earliest:
        raise AnnualPaymentError('处理月份不能早于登记或已有处理月份')
    balance = state['balance']; value = Decimal(event['amount'])
    if event['action'] == 'cancel':
        if state['used_by_wages'] or Decimal(balance['received']) or Decimal(balance['payroll_collected']):
            raise AnnualPaymentError('这份登记已用于工资或实际归还，请另行核对更正，原记录保留')
        balance['cancelled'] = balance['remaining']; balance['remaining'] = '0.00'; state['status'] = 'cancelled'
    else:
        if value > Decimal(balance['remaining']):
            raise AnnualPaymentError('本次金额超过剩余待收款，不能重复收回')
        if any(old['action'] == event['action'] and old['reference'] == event['reference'] for old in state['events']):
            raise AnnualPaymentError('这份归还凭据或工资依据已经采用，不能重复收回')
        field = 'received' if event['action'] == 'receipt' else 'payroll_collected'
        balance['remaining'] = format(Decimal(balance['remaining']) - value, '.2f')
        balance[field] = format(Decimal(balance[field]) + value, '.2f')
        if event['action'] == 'payroll_repayment':
            state['used_by_wages'].append(event['reference'])
        state['status'] = 'settled' if Decimal(balance['remaining']) == 0 else 'open'
    state['events'].append(event)
    state['version'] = len(state['events'])
    return state


def replay(registration, events):
    """重新核对保存的明细；实际接口还须逐条核对签名、员工、采用顺序及权限。"""
    entry = _registration(registration)
    if not isinstance(events, list):
        raise AnnualPaymentError('收回历史不完整，请重新核对')
    state = dict(registration=entry, status='settled' if Decimal(entry['receivable_amount'])==0 else 'open', version=0, events=[], used_by_wages=[],
                 balance=dict(remaining=entry['receivable_amount'], received='0.00', payroll_collected='0.00', cancelled='0.00'))
    seen = set()
    for value in events:
        event = _event(value)
        if event['id'] in seen:
            raise AnnualPaymentError('收回历史存在重复处理编号，请核对原记录')
        seen.add(event['id']); _apply(state, event)
    return state


def append_event(state, event, *, expected_revision, current_source_revision):
    if not isinstance(state, dict) or 'registration' not in state or 'events' not in state:
        raise AnnualPaymentError('收回余额未读完整，请重新读取')
    rebuilt = replay(state['registration'], state['events'])
    if rebuilt != state:
        raise AnnualPaymentError('收回余额与处理历史不一致，请核对原记录')
    normalized = _event(event)
    previous = next((row for row in state['events'] if row['id'] == normalized['id']), None)
    if previous:
        if previous != normalized:
            raise AnnualPaymentError('处理编号已经使用，不能改成另一笔内容')
        return deepcopy(state)
    if expected_revision != revision(state):
        raise AnnualPaymentError('待收余额已经变化，请重新读取后处理')
    # 未采用、未收款登记可作废以便重新核对，不将作废当作减免或收款。
    if normalized['action'] != 'cancel' and _source(current_source_revision) != state['registration']['source_revision']:
        raise AnnualPaymentError('原工资或任职依据已经变化，请HR核对后再继续收回')
    return _apply(deepcopy(state), normalized)
