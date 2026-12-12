"""年度需收回款重新核对与工资退还规则，原登记及每次收款均保留。

没有新型记录时保持原状态结构，便于核对旧工资当时保存的依据。
此模块不保存接口、锁定工资或推定税费，调用方仍须核对来源和角色权限。
"""
from copy import deepcopy
from decimal import Decimal
from app.services import annual_recovery_core as old
from app.services.annual_payment_projection import AnnualPaymentError

FORMAT = 'annual-recovery-recheck-v1'
BASIS_FIELDS = {'employee_id','year','annual_entitlement','annual_paid','gross_overpayment',
    'source_revision','source_id','source_overpayment','original_period'}
RECHECK_FIELDS = old.EVENT_FIELDS | {'basis','locked_through'}


def effective_registration(state):
    value = deepcopy(state['registration'])
    if 'assessment' in state:
        value.update(deepcopy(state['assessment']))
    return value


def basis(value, registration):
    if not isinstance(value,dict) or set(value)!=BASIS_FIELDS:
        raise AnnualPaymentError('重新核定的原工资依据未读完整，请重新读取')
    for key in ['employee_id','year','source_id','original_period']:
        if type(value[key]) is not type(registration[key]) or value[key]!=registration[key]:
            raise AnnualPaymentError('重新核定必须对应同一员工、年度和原工资月份')
    earned=old.money(value['annual_entitlement'],'本次年度应发');paid=old.money(value['annual_paid'],'原年度已发')
    gross=old.money(value['gross_overpayment'],'本次年度多发');source=old.money(value['source_overpayment'],'原月份本次多发')
    if gross!=max(Decimal(0),paid-earned) or source>gross:
        raise AnnualPaymentError('重新核定的年度合计与原月份多发额不一致，请核对原工资')
    return dict(employee_id=value['employee_id'],year=value['year'],source_id=value['source_id'],original_period=value['original_period'],
        annual_entitlement=format(earned,'.2f'),annual_paid=format(paid,'.2f'),gross_overpayment=format(gross,'.2f'),
        source_overpayment=format(source,'.2f'),source_revision=old._source(value['source_revision']))


def normalize_event(value, registration):
    if not isinstance(value,dict):raise AnnualPaymentError('重新核对及退还记录未读完整，请重新读取')
    action=value.get('action')
    if action=='recheck':
        if set(value)!=RECHECK_FIELDS:raise AnnualPaymentError('重新核对记录未读完整，请重新读取')
        updated=basis(value['basis'],registration);amount=old.money(value['amount'],'重新核定需收回金额')
        period=old._period(value['period']);through=old._period(value['locked_through'])
        if amount>Decimal(updated['source_overpayment']):
            raise AnnualPaymentError('重新核定需收回金额超过该原月份多发金额，请分别核对税款和缴费')
        if period<=through or updated['original_period']>through:
            raise AnnualPaymentError('重新核对的处理月份须晚于已锁定工资，原月份须有工资依据')
        return dict(id=old._text(value['id'],'重新核对编号',128),action=action,amount=format(amount,'.2f'),period=period,
            locked_through=through,reason=old._text(value['reason'],'重新核对原因',500),
            reference=old._text(value['reference'],'税款及个人缴费核对依据',500),basis=updated)
    if action == 'prior_refund':
        if set(value) != old.EVENT_FIELDS:
            raise AnnualPaymentError('原任期退还记录不完整，请核对凭据。')
        return dict(id=old._text(value['id'], '处理编号', 128), action=action,
                    amount=format(old.money(value['amount'], '原任期实际退还金额', positive=True), '.2f'),
                    period=old._period(value['period']), reason=old._text(value['reason'], '退还说明', 500),
                    reference=old._text(value['reference'], '实际退还凭据', 200))
    if action=='payroll_refund':
        if set(value)!=old.EVENT_FIELDS:raise AnnualPaymentError('工资退还记录未读完整，请重新核对')
        return dict(id=old._text(value['id'],'退还处理编号',128),action=action,
            amount=format(old.money(value['amount'],'本期工资退还金额',positive=True),'.2f'),period=old._period(value['period']),
            reason=old._text(value['reason'],'工资退还说明',500),reference=old._text(value['reference'],'工资采用依据',200))
    return old._event(value)


def _recalculate(state):
    balance=state['balance'];entry=effective_registration(state)
    held=Decimal(balance['received'])+Decimal(balance['payroll_collected'])-Decimal(balance['payroll_refunded'])-Decimal(balance.get('manual_refunded', '0.00'))
    if held<0:raise AnnualPaymentError('工资累计退还超过原已收款，请核对历史')
    due=Decimal(entry['receivable_amount'])
    balance['remaining']=format(max(Decimal(0),due-held),'.2f')
    balance['refund_due']=format(max(Decimal(0),held-due),'.2f')
    state['status']='refund_due' if held>due else 'open' if held<due else 'settled'


def _apply(state,event):
    if state['status']=='cancelled':raise AnnualPaymentError('这份登记已作废，请重新核对原登记，不能继续处理')
    earliest=state['events'][-1]['period'] if state['events'] else state['registration']['effective_period']
    if event['period']<earliest:raise AnnualPaymentError('处理月份不能早于已有核定或处理月份')
    if event['action']=='recheck':
        if event['locked_through'] < effective_registration(state)['locked_through']:
            raise AnnualPaymentError('已锁定工资的核对范围不能倒退，请重新读取')
        if 'format' not in state:
            state['format']=FORMAT;state['balance'].update(payroll_refunded='0.00',refund_due='0.00')
        state['assessment']={**event['basis'], 'receivable_amount':event['amount'],'effective_period':event['period'],
            'locked_through':event['locked_through'],'reason':event['reason'],'verification_basis':event['reference']}
        _recalculate(state)
    elif 'format' not in state:
        # 无重新核对记录时，旧结构及每项金额完整保留，不额外写入默认退款字段。
        if event['action'] in ('payroll_refund', 'prior_refund'):raise AnnualPaymentError('原登记尚无重新核定的待退金额，不能登记退还')
        return old._apply(state,event)
    else:
        balance=state['balance'];amount=Decimal(event['amount']);action=event['action']
        if action=='cancel':
            if state['used_by_wages'] or any(Decimal(balance[k]) for k in ['received','payroll_collected','payroll_refunded']):
                raise AnnualPaymentError('这份登记已收款或用于工资，只能重新核对，不能冒充未采用登记作废')
            balance['cancelled']=balance['remaining'];balance['remaining']='0.00';balance['refund_due']='0.00';state['status']='cancelled'
        else:
            if action.startswith('payroll_') and event['reference'] in state['used_by_wages']:
                raise AnnualPaymentError('同一份工资依据已经用于本登记，不能重复收回或退还')
            if any(e['action']==action and e['reference']==event['reference'] for e in state['events']):
                raise AnnualPaymentError('这份归还或工资依据已经采用，不能重复处理')
            if action in ('payroll_refund', 'prior_refund'):
                if amount>Decimal(balance['refund_due']):raise AnnualPaymentError('本期退还超过已核定待退金额，不能重复退还')
                field = 'manual_refunded' if action == 'prior_refund' else 'payroll_refunded'
                balance[field] = format(Decimal(balance.get(field, '0.00')) + amount, '.2f')
            else:
                if amount>Decimal(balance['remaining']):raise AnnualPaymentError('本次金额超过剩余待收款，不能重复收回')
                field='received' if action=='receipt' else 'payroll_collected'
                balance[field]=format(Decimal(balance[field])+amount,'.2f')
            if action.startswith('payroll_'):state['used_by_wages'].append(event['reference'])
            _recalculate(state)
    state['events'].append(deepcopy(event));state['version']=len(state['events'])
    return state


def replay(registration,events):
    state=old.replay(registration,[])
    if not isinstance(events,list):raise AnnualPaymentError('重新核对历史未读完整，请重新读取')
    seen=set()
    for value in events:
        event=normalize_event(value,state['registration'])
        if event['id'] in seen:raise AnnualPaymentError('处理历史存在重复编号，请核对原记录')
        seen.add(event['id']);_apply(state,event)
    return state


def append_event(state,event,*,expected_revision,current_source_revision):
    if not isinstance(state,dict) or 'registration' not in state or 'events' not in state:
        raise AnnualPaymentError('原核定及收退款历史未读完整，请重新读取')
    if replay(state['registration'],state['events'])!=state:
        raise AnnualPaymentError('原核定余额与处理历史不一致，请核对原记录')
    normalized=normalize_event(event,state['registration'])
    previous=next((v for v in state['events'] if v['id']==normalized['id']),None)
    if previous:
        if previous!=normalized:raise AnnualPaymentError('处理编号已用于另一笔内容，不能重复采用')
        return deepcopy(state)
    if expected_revision!=old.revision(state):raise AnnualPaymentError('核定或待收退款余额已经变化，请重新读取后处理')
    if normalized['action']!='cancel':
        expected=normalized['basis']['source_revision'] if normalized['action']=='recheck' else effective_registration(state)['source_revision']
        if old._source(current_source_revision)!=expected:
            raise AnnualPaymentError('原工资或任职依据已变化，请重新核对需收回及待退金额')
    return _apply(deepcopy(state),normalized)


def payroll_returns(period,employee_id,states):
    """列出本期应在工资中退还的款；不以当月正常工资多少截减已核定待退数。"""
    old._period(period)
    if type(employee_id) is not int or employee_id<=0 or not isinstance(states,list):
        raise AnnualPaymentError('工资退还的员工或明细未读完整，请重新读取')
    result=[];ids=set();sources=set()
    for state in states:
        if not isinstance(state,dict) or 'registration' not in state or 'events' not in state:
            raise AnnualPaymentError('工资退还明细未读完整，请重新读取')
        if replay(state['registration'],state['events'])!=state:
            raise AnnualPaymentError('工资退还余额和原历史不一致，请核对原记录')
        entry=effective_registration(state)
        if entry['employee_id']!=employee_id or entry['id'] in ids:
            raise AnnualPaymentError('工资退还的员工或登记编号重复，请核对原登记')
        ids.add(entry['id'])
        if state['status']=='cancelled':continue
        if entry['source_id'] in sources:raise AnnualPaymentError('同一笔原年度款出现重复核定，请核对原记录')
        sources.add(entry['source_id'])
        if state['events'] and state['events'][-1]['period']>period:
            raise AnnualPaymentError('已有较晚月份的收退款记录，请核对工资采用顺序')
        if entry['effective_period']>period:continue
        amount=state['balance'].get('refund_due','0.00')
        if Decimal(amount)>0:
            result.append(dict(registration_id=entry['id'],original_period=entry['original_period'],
                expected_revision=old.revision(state),refund_before=amount,amount=amount,refund_after='0.00'))
    return sorted(result,key=lambda r:(r['original_period'],r['registration_id']))
