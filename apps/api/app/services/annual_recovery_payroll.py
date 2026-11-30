"""年度待收款用于工资；不提交事务，随工资锁定一起采用。"""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from sqlalchemy import select
from app.models.annual_payment import AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent
from app.models.payroll import PayrollDetail, PayrollTask
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_recovery_core import append_event, revision, money
from app.services.annual_recovery_allocation import allocate
from app.services.annual_recovery_store import books_for, preview_for, event_values
from app.services.annual_payment_ledger import signed

POLICY = 'annual-recovery-payroll-v1'


def event_key(detail_id, registration_id):
    return f'payroll:{detail_id}:annual-recovery:{registration_id}'


def wage_event(detail, allocation):
    return dict(id=event_key(detail.id, allocation['record_id']), action='payroll_repayment',
        amount=allocation['applied'], period=detail.period, reason='本期锁定工资扣回年度多发款',
        reference=f'payroll-detail:{detail.id}')


async def context_for(db, employee, period):
    rows, events, books = await books_for(db, employee.id)
    if not rows: return None
    active = [b for b in books if b['state']['status']!='cancelled']
    if not active: return None
    tokens = {}; choices = {}
    for year in sorted({b['state']['registration']['year'] for b in active}):
        candidates, token, _ = await preview_for(db, employee, year)
        tokens[str(year)] = token; choices[str(year)] = candidates
    for book in active:
        entry = book['state']['registration']
        if entry['source_revision'] != tokens[str(entry['year'])]:
            raise AnnualPaymentError('原年度工资或任职依据已变化，请先由HR重新核对需收回金额')
        if book['state']['events'] and book['state']['events'][-1]['period']>period:
            raise AnnualPaymentError('已有较晚月份的年度收回记录，请核对工资采用顺序')
    return dict(books=deepcopy(books), source_tokens=tokens, candidates=choices,
        registrations=[dict(id=r.id,digest=r.digest) for r in rows], events=[dict(id=e.id,digest=e.digest) for e in events])


def overpayment_acknowledged(context, year, period):
    if context is None: return False
    candidates = context['candidates'].get(str(year), [])
    covered = {b['state']['registration']['source_id'] for b in context['books']
        if b['state']['status']!='cancelled' and b['state']['registration']['effective_period']<=period}
    return bool(candidates) and all(c['source_id'] in covered for c in candidates)


def allocation_for(period, employee_id, available_pay, outstanding, current, context):
    combined = allocate(period, employee_id, format(available_pay,'.2f'), outstanding, current,
        [b['state'] for b in context['books']])
    records = {b['state']['registration']['id']: b['record_id'] for b in context['books']}
    recovery = dict(policy=POLICY, context=deepcopy(context), available_pay=format(available_pay,'.2f'),
        annual_recoveries=[dict(row,record_id=records[row['registration_id']]) for row in combined['annual_recoveries']],
        annual_recovery_total=combined['annual_recovery_total'], remaining_pay=combined['remaining_pay'])
    ordinary = dict(combined['ordinary'], remaining_pay=combined['remaining_pay'])
    return ordinary, recovery


def check_payload(proof):
    payload = proof.get('sources',{}).get('recovery')
    if payload is None: return
    try:
        if not isinstance(payload,dict) or set(payload)!={'policy','context','available_pay','annual_recoveries','annual_recovery_total','remaining_pay'} or payload['policy']!=POLICY:
            raise ValueError()
        ordinary = proof['sources']['allocation']
        items = [row['source'] for row in ordinary['applied']]
        old = [row for row in items if row['period']<proof['period']]
        current = [row for row in items if row['period']==proof['period']]
        if len(old)+len(current)!=len(items): raise ValueError()
        rebuilt_ordinary, rebuilt = allocation_for(proof['period'],proof['employee_id'],
            money(payload['available_pay'],'本期可扣工资'),old,current,payload['context'])
        if rebuilt!=payload or rebuilt_ordinary!=ordinary:
            raise ValueError()
        if money(proof['available_pay'],'原待扣可用金额')+money(payload['annual_recovery_total'],'年度本期扣回')!=money(payload['available_pay'],'本期可扣工资'):
            raise ValueError()
        if proof['sources']['result']['net_pay']!=payload['remaining_pay']:
            raise ValueError()
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise AnnualPaymentError('年度收回和原待扣款的分配依据无法核对，请重新试算') from None


async def check_adoption(db, registration, event, before):
    """核对每条工资收回确实来自对应员工的锁定工资及当时余额。"""
    from app.services.annual_payment_ledger import check_basis
    data = event.event
    prefix = 'payroll-detail:'
    try:
        if not data['reference'].startswith(prefix): raise ValueError()
        detail_id = int(data['reference'][len(prefix):])
        result = (await db.execute(select(AnnualPayrollRecord,PayrollDetail,PayrollTask)
            .select_from(AnnualPayrollRecord).join(PayrollDetail,PayrollDetail.id==AnnualPayrollRecord.detail_id)
            .join(PayrollTask,PayrollTask.id==PayrollDetail.task_id)
            .where(AnnualPayrollRecord.detail_id==detail_id))).one_or_none()
        if result is None: raise ValueError()
        row, detail, task = result
        check_basis(row.basis)
        payload = row.basis['sources']['recovery']
        allocations = [r for r in payload['annual_recoveries'] if r['record_id']==registration.id]
        states = [r['state'] for r in payload['context']['books'] if r['record_id']==registration.id]
        if len(allocations)!=1 or states!=[before]: raise ValueError()
        allocation = allocations[0]
        if (data!=wage_event(detail,allocation) or detail.employee_id!=registration.employee_id
            or row.employee_id!=registration.employee_id or task.period!=detail.period or row.period!=detail.period
            or detail.status not in ('locked','adjusted') or task.status!='locked'
            or detail.annual_payroll_basis!=row.basis or row.digest!=row.basis['digest']
            or event.created_by!=row.created_by or allocation['registration_id']!=registration.request_key
            or allocation['expected_revision']!=revision(before)):
            raise ValueError()
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise AnnualPaymentError('年度工资扣回与原登记无法对应，请联系HR核对，原工资保留') from None


async def verify_links(db, employee_id, wage_rows):
    expected = {}
    for row in wage_rows:
        payload = row.basis.get('sources',{}).get('recovery')
        if payload is None: continue
        check_payload(row.basis)
        for allocation in payload['annual_recoveries']:
            key = event_key(row.detail_id,allocation['record_id'])
            if key in expected: raise AnnualPaymentError('年度工资重复采用同一收回登记，请核对原记录')
            expected[key] = (row,allocation)
    events = list((await db.scalars(select(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==employee_id))).all())
    actual = {e.request_key:e for e in events if isinstance(e.event,dict) and e.event.get('action')=='payroll_repayment'}
    if set(actual)!=set(expected):
        raise AnnualPaymentError('年度工资扣回记录缺失或多出，请核对原工资和收回历史')
    for key,(row,allocation) in expected.items():
        e = actual[key]
        if (e.registration_id!=allocation['record_id'] or e.event!=wage_event(SimpleNamespace(id=row.detail_id,period=row.period),allocation)
            or e.digest!=signed(event_values(e)) or e.created_by!=row.created_by):
            raise AnnualPaymentError('年度工资扣回记录无法核对，请联系HR检查')


async def record_for_payroll(db, detail, proof, actor_id):
    payload = proof.get('sources',{}).get('recovery')
    if payload is None: return
    check_payload(proof)
    rows, events, books = await books_for(db, detail.employee_id)
    context = payload['context']
    if (context['books']!=books or context['registrations']!=[dict(id=r.id,digest=r.digest) for r in rows]
        or context['events']!=[dict(id=e.id,digest=e.digest) for e in events]):
        raise AnnualPaymentError('年度待收余额已经变化，请重新试算后再锁定')
    known = {r.id:r for r in rows}; states = {b['record_id']:b['state'] for b in books}
    for allocation in payload['annual_recoveries']:
        row = known[allocation['record_id']]; before = states[row.id]
        event = wage_event(detail,allocation)
        if any(e.request_key==event['id'] for e in events) or any(r.request_key==event['id'] for r in rows):
            raise AnnualPaymentError('本期工资扣回编号已经采用，请核对原记录')
        after = append_event(before,event,expected_revision=allocation['expected_revision'],
            current_source_revision=context['source_tokens'][str(row.year)])
        if after['balance']['remaining']!=allocation['remaining_after']:
            raise AnnualPaymentError('本期年度扣回后余额不一致，请重新试算')
        saved = AnnualRecoveryEvent(employee_id=detail.employee_id,registration_id=row.id,version=after['version'],
            request_key=event['id'],receipt_key=None,event=after['events'][-1],created_by=actor_id)
        saved.digest = signed(event_values(saved));db.add(saved)
    await db.flush()
