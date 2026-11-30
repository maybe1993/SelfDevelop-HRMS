"""年度收回与原待扣款的同次分配；调用方另行核对个税和原缴费。

按原月份先后处理，同月原缴费、考勤待扣款在先，年度收回在后。
这里只分配已经核对的可扣工资，不登记收款、不修改税费或旧工资。
"""
from copy import deepcopy
from decimal import Decimal
from app.services.annual_deduction_components import checked_component
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_recovery_core import money, revision, _period
from app.services.annual_recovery_recheck import replay, effective_registration


def allocate(period, employee_id, available_pay, outstanding, current, recoveries):
    _period(period)
    available = money(available_pay, '本期可扣工资')
    if type(employee_id) is not int or employee_id <= 0:
        raise AnnualPaymentError('请选择有效员工')
    if not all(isinstance(rows, list) for rows in (outstanding, current, recoveries)):
        raise AnnualPaymentError('待扣款和年度收回清单未读完整，请重新核对')
    ordinary = [checked_component(row) for row in outstanding + current]
    ordinary_ids = [row['source_id'] for row in ordinary]
    if len(set(ordinary_ids)) != len(ordinary_ids):
        raise AnnualPaymentError('同一笔原待扣来源出现多次，不能重复扣回')
    if (any(row['period'] >= period for row in ordinary[:len(outstanding)])
            or any(row['period'] != period for row in ordinary[len(outstanding):])):
        raise AnnualPaymentError('原待扣月份与本期月份不一致，请核对工资采用顺序')
    queue = [((row['period'], 0, row['order'], row['source_id']), 'ordinary', row) for row in ordinary]
    seen = set(); source_ids = set()
    for original in recoveries:
        if not isinstance(original, dict) or 'registration' not in original or 'events' not in original:
            raise AnnualPaymentError('年度收回历史不完整，请重新读取')
        state = replay(original['registration'], original['events'])
        if state != original:
            raise AnnualPaymentError('年度收回余额与历史不一致，请核对原记录')
        entry = effective_registration(state); key = entry['id']
        if entry['employee_id'] != employee_id or key in seen:
            raise AnnualPaymentError('年度收回的员工或登记编号不一致，不能重复扣回')
        seen.add(key)
        if state['status'] != 'cancelled':
            if entry['source_id'] in source_ids:
                raise AnnualPaymentError('同一笔原年度款已登记收回，请核对原记录，不能重复扣回')
            source_ids.add(entry['source_id'])
        if state['events'] and state['events'][-1]['period'] > period:
            raise AnnualPaymentError('已有较晚月份的年度收回记录，请核对工资采用顺序')
        zero_review = state['status']=='settled' and entry['receivable_amount']=='0.00'
        if entry['effective_period'] > period or (state['status'] != 'open' and not zero_review):
            continue
        queue.append(((entry['original_period'], 1, 0, key), 'annual_recovery', state))
    remaining = available; applied = []; pending = []; annual = []
    for _, kind, value in sorted(queue, key=lambda row: row[0]):
        if kind == 'ordinary':
            amount = Decimal(value['amount']); take = min(remaining, amount)
            applied.append(dict(source=deepcopy(value), applied=format(take, '.2f')))
            if amount > take:
                pending.append(dict(deepcopy(value), amount=format(amount - take, '.2f')))
        else:
            amount = Decimal(value['balance']['remaining']); take = min(remaining, amount)
            annual.append(dict(registration_id=value['registration']['id'],
                original_period=value['registration']['original_period'],
                expected_revision=revision(value), remaining_before=format(amount, '.2f'),
                applied=format(take, '.2f'), remaining_after=format(amount - take, '.2f')))
        remaining -= take
    ordinary_total = sum((Decimal(row['applied']) for row in applied), Decimal(0))
    recovery_total = sum((Decimal(row['applied']) for row in annual), Decimal(0))
    return dict(ordinary=dict(applied=applied, outstanding=pending,
                             applied_total=format(ordinary_total, '.2f'),
                             carry_total=format(sum((Decimal(row['amount']) for row in pending), Decimal(0)), '.2f')),
                annual_recoveries=annual, annual_recovery_total=format(recovery_total, '.2f'),
                applied_total=format(ordinary_total + recovery_total, '.2f'),
                remaining_pay=format(remaining, '.2f'))
