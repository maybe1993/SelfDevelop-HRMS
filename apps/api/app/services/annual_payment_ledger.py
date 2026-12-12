"""内部工资采用记录；不提交事务，随工资锁定一起成功或撤回。"""
import hashlib
import hmac
import json
import re
from decimal import Decimal
from sqlalchemy import select
from app.core.config import get_settings
from app.models.hr import LifecycleEvent
from app.core.employment_dates import employment_day
from app.models.annual_payment import AnnualPayrollRecord, AnnualBalanceEvent
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.system import Employee
from app.services.annual_payment_projection import AnnualPaymentError, settle_deductions, _amount

POLICY='annual-payroll-v1'


def signed(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    return hmac.new(get_settings().SECRET_KEY.encode(),raw,hashlib.sha256).hexdigest()


def checked_period(period):
    if not isinstance(period,str) or not re.fullmatch(r'(?:19|[2-9]\d)\d{2}-(?:0[1-9]|1[0-2])',period):
        raise AnnualPaymentError('年度款的工资月份无效，请重新核对')
    if int(period[:4])>9998:raise AnnualPaymentError('年度款的工资年份无效')
    return int(period[:4])


def basis(employee_id, period, *, concentrated_amount, available_pay, incurred, prior_carry, previous, sources):
    checked_period(period)
    amount=_amount(concentrated_amount,'本期年度款')
    if amount!=amount.quantize(Decimal('.01')):
        raise AnnualPaymentError('本期年度款须核对到分')
    if isinstance(sources, dict) and 'reopened_from' in sources:
        from app.services.payroll_reopen_annual import annual_settlement
        settled = annual_settlement(available_pay, incurred, prior_carry, sources)
    else:
        settled=settle_deductions(available_pay,incurred,prior_carry)
    proof=dict(policy=POLICY,employee_id=employee_id,period=period,concentrated_amount=format(amount,'.2f'),
               available_pay=format(available_pay,'.2f'),incurred_deductions=format(incurred,'.2f'),
               prior_carry=format(prior_carry,'.2f'),previous=previous,sources=sources,
               settlement={k:format(v,'.2f') for k,v in settled.items()})
    proof['digest']=signed(proof)
    return proof


def check_basis(proof):
    try:
        if not isinstance(proof,dict) or proof.get('policy')!=POLICY:raise ValueError()
        rebuilt=basis(proof['employee_id'],proof['period'],concentrated_amount=Decimal(proof['concentrated_amount']),
            available_pay=Decimal(proof['available_pay']),incurred=Decimal(proof['incurred_deductions']),
            prior_carry=Decimal(proof['prior_carry']),previous=proof['previous'],sources=proof['sources'])
        if rebuilt!=proof:raise ValueError()
        from app.services.annual_recovery_payroll import check_payload
        check_payload(proof)
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise AnnualPaymentError('年度款或待扣款依据无法完整核对，请重新试算') from None


def opening_carry(proof):
    source=proof.get('sources',{})
    value=Decimal(str(source.get('opening_carry',0)))
    _amount(value,'期初待扣款')
    if value:
        from app.services.annual_deduction_components import checked_component
        opening=source.get('opening')
        if source.get('kind')!='annual-payroll-live-v1' or not isinstance(opening,dict):
            raise AnnualPaymentError('期初待扣款缺少核对依据')
        rows=[checked_component(r) for r in opening.get('pending_deductions',[])]
        if sum((Decimal(r['amount']) for r in rows),Decimal(0))!=value:
            raise AnnualPaymentError('期初待扣款合计和明细不一致')
    return value


async def history(db, employee_id, year, *, before_detail=None):
    if type(year) is not int or not 1900<=year<=9998:
        raise AnnualPaymentError('年度款的工资年份无效')
    # 年度款按年统计，待扣款按员工连续结转，不能到一月就清空。
    rows=(await db.execute(select(AnnualPayrollRecord,PayrollDetail,PayrollTask).select_from(AnnualPayrollRecord).join(PayrollDetail,PayrollDetail.id==AnnualPayrollRecord.detail_id)
        .join(PayrollTask,PayrollTask.id==PayrollDetail.task_id)
        .where(AnnualPayrollRecord.employee_id==employee_id)
        .order_by(AnnualPayrollRecord.period).execution_options(populate_existing=True))).all()
    from app.services.annual_balance_store import values as review_values
    events=list((await db.scalars(select(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id==employee_id)
        .order_by(AnnualBalanceEvent.version))).all())
    # 收退款事件始终追溯原登记。余额、工资和下一月的计算采用当前有效明细。
    from app.services.annual_recovery_payroll import verify_links
    from app.services.payroll_reopen_annual import effective_rows
    await verify_links(db,employee_id,[row for row,_,_ in rows])
    # 同月返聘后，原垫付款继续以原版工资为依据。不能把旧申报记录再算作本月收入。
    archives = {}
    rows = await effective_rows(db, rows, archives=archives)
    if before_detail is not None:
        if not rows or rows[-1][1].id != before_detail.id or before_detail.employee_id != employee_id:
            raise AnnualPaymentError('这笔工资之后已有年度发放，请先核对后续记录。')
        # 调用方已校验整段历史。本期原工资之后的处理记录在新工资算出后逐笔核对。
    # 原工资和收付款全部核对。只有真实返聘记录才能开始新任期。
    hires = list((await db.scalars(select(LifecycleEvent).where(
        LifecycleEvent.employee_id == employee_id, LifecycleEvent.action == 'rehire'
    ).order_by(LifecycleEvent.id))).all())
    terms = {0: []}
    last_start = None
    for entry in hires:
        if entry.status_before != 'left' or (last_start and entry.effective_date <= last_start):
            raise AnnualPaymentError('返聘日期或离职记录不一致，请先核对员工任职记录。')
        last_start = entry.effective_date
        terms[entry.id] = []
    current = hires[-1].id if hires else 0
    if current:
        employee = await db.get(Employee, employee_id)
        if not employee.hire_date or employment_day(employee.hire_date) != last_start:
            raise AnnualPaymentError('返聘日期和档案入职日期不一致，请先核对员工任职记录。')
    starts = {r.id: r.effective_date.isoformat() for r in hires}
    owners = {}
    previous_term = 0
    for triple in rows:
        row = triple[0]
        check_basis(row.basis)
        ctx = row.basis.get('sources', {}).get('context', {})
        term = ctx.get('rehire_event_id', 0)
        if (type(term) is not int or term not in terms or term < previous_term
                or (term and (ctx.get('rehire_date') != starts[term] or row.period < starts[term][:7]))):
            raise AnnualPaymentError('原工资与返聘日期不符，请核对任职记录和原工资。')
        terms[term].append(triple)
        owners[row.id] = term
        previous_term = term
    archived_sources = {}
    for term, (sealed, _, _) in archives.items():
        if term not in terms or owners[sealed.id] <= term:
            raise AnnualPaymentError('原垫付款与任职日期不符，请先核对原工资。')
        for source in sealed.basis['sources']['allocation']['outstanding']:
            archived_sources[sealed.id, source['source_id']] = term
    anchors={r.id:i for i,(r,_,_) in enumerate(rows)}
    event_terms = {}
    last_anchors = {}
    for number,event in enumerate(events,1):
        checked_period(event.effective_period)
        required={'id','source_id','action','amount','reason','reference'}
        if (not isinstance(event.event,dict) or set(event.event)!=required
                or any(not isinstance(v,str) for v in event.event.values())):
            raise AnnualPaymentError('待扣款核定内容不完整，请联系HR检查')
        event_term = archived_sources.get((event.anchor_id, event.event['source_id']), owners.get(event.anchor_id))
        event_terms[event.id] = event_term
        if (event.version!=number or event.anchor_id not in anchors or anchors[event.anchor_id]<last_anchors.get(event_term, -1)
                or event.request_key!=event.event.get('id') or event.digest!=signed(review_values(event))):
            raise AnnualPaymentError('待扣款核定记录无法连续核对，请联系HR检查')
        last_anchor=anchors[event.anchor_id]
        last_anchors[event_term] = last_anchor
        anchor=rows[last_anchor][0]
        if event.effective_period<=anchor.period:
            raise AnnualPaymentError('待扣款处理月份须晚于原锁定工资月份')
        expected_receipt=hashlib.sha256(event.event['reference'].encode()).hexdigest() if event.event.get('action')=='receipt' else None
        if event.receipt_key!=expected_receipt:
            raise AnnualPaymentError('实际归还凭据无法核对，请联系HR检查')
    results = {}
    balances = {}
    for term, group in terms.items():
        scoped = [e for e in events if event_terms[e.id] == term]
        if term in archives:
            # 只在原任期余额页恢复被替换的旧明细。年度计薪仍仅采用当前工资。
            balances[term] = _term_history(employee_id, year, [*group, archives[term]], scoped)
            scoped = [e for e in scoped if e.anchor_id != archives[term][0].id]
        if before_detail is not None and term == owners[rows[-1][0].id]:
            if term != current and (not current or before_detail.period != starts[current][:7]):
                raise AnnualPaymentError('原工资不属于本次任职，请先核对原任期。')
            # 同月返聘时只从原任期的试算底数中扣除被替换的那一笔。原件仍永久保留。
            scoped = [e for e in scoped if e.anchor_id != group[-1][0].id]
            group = group[:-1]
        results[term] = _term_history(employee_id, year, group, scoped)
    for term, boundary in zip(terms, hires):
        results[term].update(end_event=boundary.id, next_hire=boundary.effective_date, start_event=term)
        if term in balances:
            balances[term].update(end_event=boundary.id, next_hire=boundary.effective_date, start_event=term)
    state = results.pop(current)
    if balances:
        state['balance_archives'] = [balances.get(term, old) for term, old in results.items()
                                     if term in balances or old['rows']]
    state.update(rehire_event_id=current, rehire_date=starts.get(current), prior_terms=[
        old for old in results.values() if old['rows']])
    return state


def _term_history(employee_id, year, rows, events):
    from app.services.annual_balance_store import replay
    anchors = {r.id: i for i, (r, _, _) in enumerate(rows)}
    carry=Decimal(0);paid=Decimal(0);versions=[];review_refs=[];outstanding=None;review_state=None;balance_state=None
    for row,detail,task in rows:
        proof=row.basis
        if not versions:carry=opening_carry(proof)
        if (row.digest!=proof['digest'] or row.employee_id!=detail.employee_id or row.period!=detail.period
                or proof['employee_id']!=employee_id or proof['period']!=row.period
                or detail.status not in ('locked','adjusted') or detail.annual_payroll_basis!=proof
                or task.status!='locked' or task.period!=detail.period
                or Decimal(proof['concentrated_amount'])!=row.concentrated_amount
                or Decimal(proof['incurred_deductions'])!=row.incurred_deductions
                or Decimal(proof['settlement']['applied'])!=row.applied_deductions
                or Decimal(proof['settlement']['carry'])!=row.carry_balance
                or Decimal(proof['prior_carry'])!=carry or proof['previous']!=versions
                or proof.get('sources',{}).get('context',{}).get('review_events',[])!=review_refs):
            raise AnnualPaymentError('年度发放和待扣款记录无法连续核对，请先核对原锁定工资')
        carry=row.carry_balance
        if row.period.startswith(f'{year:04d}-'):paid+=row.concentrated_amount
        versions.append(dict(id=row.id,period=row.period,digest=row.digest))
        outstanding=proof.get('sources',{}).get('allocation',{}).get('outstanding')
        review_state=None
        anchored=[e for e in events if e.anchor_id==row.id]
        live=proof.get('sources',{}).get('kind')=='annual-payroll-live-v1'
        if anchored and any(e.effective_period>next_row.period for next_row,_,_ in rows[anchors[row.id]+1:] for e in anchored):
            raise AnnualPaymentError('核定处理月份晚于后续工资，请先核对处理顺序')
        if live or anchored:
            balance_state,outstanding=replay(employee_id,row,anchored,previous=balance_state)
            carry=sum((Decimal(r['amount']) for r in outstanding),Decimal(0))
            if anchored:review_state=balance_state
        else:balance_state=None
        review_refs.extend(dict(id=e.id,digest=e.digest) for e in anchored)
    return dict(rows=[row for row,_,_ in rows],paid=paid,carry=carry,previous=versions,
                outstanding=outstanding,review_state=review_state,balance_state=balance_state,review_events=review_refs,
                review_not_before=max((e.effective_period for e in events),default=None))


async def record(db, detail, proof, actor_id):
    """调用方完成权限、工资及税务复核后，在锁定事务中登记；不用于试算。"""
    check_basis(proof)
    if detail.status not in ('locked','adjusted') or detail.annual_payroll_basis!=proof:
        raise AnnualPaymentError('只有与本次依据一致的锁定工资才能登记年度款')
    if detail.employee_id!=proof['employee_id'] or detail.period!=proof['period']:
        raise AnnualPaymentError('年度款与工资的员工或月份不一致')
    task=await db.get(PayrollTask,detail.task_id)
    if task is None or task.status!='locked' or task.period!=detail.period:
        raise AnnualPaymentError('工资任务尚未锁定或月份不一致，不能登记年度款')
    await db.execute(select(Employee.id).where(Employee.id==detail.employee_id).with_for_update(key_share=True))
    state=await history(db,detail.employee_id,checked_period(detail.period))
    context = proof.get('sources', {}).get('context', {})
    if (context.get('rehire_event_id', 0) != state['rehire_event_id']
            or context.get('rehire_date') != state['rehire_date']):
        raise AnnualPaymentError('员工任职记录已变化，请重新试算后再锁定。')
    if any(old['rows'][-1].period >= detail.period for old in state['prior_terms']):
        raise AnnualPaymentError('原任期已有这期或更晚的工资，请先核对同月两段任职的工资明细。')
    if state['review_not_before'] and detail.period<state['review_not_before']:
        raise AnnualPaymentError('工资月份早于待扣款核定处理月份，请重新核对')
    existing=next((r for r in state['rows'] if r.period==detail.period),None)
    if existing:
        if existing.detail_id==detail.id and existing.basis==proof:return existing
        raise AnnualPaymentError('该员工本月已有采用年度款或待扣款的锁定工资，请通过调整处理，不能重复登记')
    if state['rows'] and state['rows'][-1].period>=detail.period:
        raise AnnualPaymentError('已有较晚月份采用年度款或待扣款，请先核对发放顺序')
    expected_carry=state['carry']+(opening_carry(proof) if not state['rows'] else Decimal(0))
    if (proof['previous']!=state['previous'] or Decimal(proof['prior_carry'])!=expected_carry
            or proof.get('sources',{}).get('context',{}).get('review_events',[])!=state['review_events']):
        raise AnnualPaymentError('已有工资采用记录发生变化，请重新试算后再锁定')
    row=AnnualPayrollRecord(employee_id=detail.employee_id,period=detail.period,detail_id=detail.id,
        concentrated_amount=Decimal(proof['concentrated_amount']),incurred_deductions=Decimal(proof['incurred_deductions']),
        applied_deductions=Decimal(proof['settlement']['applied']),carry_balance=Decimal(proof['settlement']['carry']),
        basis=proof,digest=proof['digest'],created_by=actor_id)
    db.add(row);await db.flush()
    from app.services.annual_recovery_payroll import record_for_payroll
    await record_for_payroll(db,detail,proof,actor_id,ledger=state)
    return row
