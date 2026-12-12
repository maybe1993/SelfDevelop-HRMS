"""年度款工资接入：当期来源、扣回分项及锁定前重新核对。"""
import json
from dataclasses import asdict, replace
from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import select
from app.core.employment_dates import employment_day
from app.services.payroll_employment import last_pay_day, explicit_pay_end
from app.models.annual_payment import AnnualPaymentPlan
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, PayrollDetailItem
from app.services.annual_payment_projection import AnnualPaymentError, year_entitlement, scheduled_amount, _amount
from app.services.annual_deduction_components import checked_component, allocate_components
from app.services.annual_payment_ledger import history, basis, signed, checked_period, check_basis
from app.services.payroll_inputs import period_bounds
from app.services.payroll_calc import SalaryItem, run_payroll, collect_references, q2, PayrollRuleError
from app.services.payroll_insurance import daily_rate, hourly_rate, overtime_pay
from app.services.annual_recovery_recheck import effective_registration, payroll_returns


def canonical(value):
    return json.loads(json.dumps(value,default=str,sort_keys=True))


def checked_opening(value,year,employee_id=None):
    if value is None:return None
    if not isinstance(value,dict) or set(value)!={'through_period','paid_annual','pending_deductions'}:
        raise AnnualPaymentError('请完整核对接续月份、已发年度款和待扣明细')
    through=value['through_period'];checked_period(through)
    if not (through.startswith(f'{year}-') or through==f'{year-1}-12'):
        raise AnnualPaymentError('接续月份应为本年或上年12月')
    paid=value['paid_annual']
    if isinstance(paid,(bool,float)) or not isinstance(paid,(str,int,Decimal)):
        raise AnnualPaymentError('请填写核对到分的已发年度款')
    try:
        paid=Decimal(paid);_amount(paid,'已发年度款')
        if paid!=q2(paid):raise ValueError()
    except (ValueError,TypeError,ArithmeticError):raise AnnualPaymentError('请填写核对到分的已发年度款') from None
    if through==f'{year-1}-12' and paid>0:
        raise AnnualPaymentError('接续到上年12月时，本年已发年度款请填写0；上年的待扣款仍可保留。')
    rows=value['pending_deductions']
    if not isinstance(rows,list) or len(rows)>2000:raise AnnualPaymentError('待扣款清单无效或超过2000条，请先核对')
    normalized=[]
    for index,row in enumerate(rows):
        if employee_id is not None and isinstance(row,dict) and set(row)=={'period','category','amount','label','tax_treatment'}:
            row=checked_component(dict(**row,order=index,source_id=f'opening:{employee_id}:{year}:{index}',tax_source_token='0'*64))
            row['tax_source_token']=signed(dict(employee_id=employee_id,year=year,through_period=through,
                item={k:v for k,v in row.items() if k!='tax_source_token'}))
        normalized.append(checked_component(row))
    rows=normalized
    if len({r['source_id'] for r in rows})!=len(rows) or any(r['period']>through for r in rows):
        raise AnnualPaymentError('接续待扣款有重复来源或晚于接续月份')
    return dict(through_period=through,paid_annual=format(paid,'.2f'),pending_deductions=rows)


def annual_item(items,field,kind,label):
    direct=[i for i in items if i.item_type==kind and field in collect_references(i.formula)]
    if len(direct)!=1 or direct[0].item_type!=kind or direct[0].formula.strip()!=field:
        raise AnnualPaymentError(f'请在工资方案中将「{label}」单独设为一个{ "收入" if kind=="income" else "扣款"}项目，公式直接选择该金额')
    affected={direct[0].code}
    for _ in items:
        for i in items:
            if collect_references(i.formula)&affected:affected.add(i.code)
    if any(i.code in affected and i.code!=direct[0].code and i.item_type==kind for i in items):
        raise AnnualPaymentError(f'同类计薪项目再次采用「{label}」，请将合计项目改为仅统计，避免重复')
    return direct[0]


def refund_item(items):
    field='annual_recovery_refund'
    direct=[i for i in items if i.item_type in ('income','deduction') and field in collect_references(i.formula)]
    if len(direct)!=1 or direct[0].item_type!='deduction' or ''.join(direct[0].formula.split())!='-'+field or not direct[0].allow_negative:
        raise AnnualPaymentError('请将「年度多收款本期退还」单列为允许负数的扣款项目，使用该退还金额的负数，避免计入税前收入')
    affected={direct[0].code,field}
    for _ in items:
        for i in items:
            if collect_references(i.formula)&affected:affected.add(i.code)
    if any(i.code in affected and i.code!=direct[0].code and i.item_type in ('income','deduction') for i in items):
        raise AnnualPaymentError('其他收入或扣款再次采用年度退还，请改为仅统计，避免重复退还或重复扣款')


def confirmed_rehire_profiles(profiles, rehire):
    # 返聘后的首份工资必须由薪资专员重新保存。旧档案中预设的后续调薪也不能自动带入。
    active = [p for p in profiles if p.status == 'active' and p.effective_from >= rehire.effective_date]
    latest = {p.effective_from: p for p in sorted(active, key=lambda p: p.id)}
    if rehire.effective_date not in latest or any(p.created_at <= rehire.created_at for p in latest.values()):
        raise AnnualPaymentError('请薪资专员在薪资档案中以返聘日为生效日期，新增档案或复制原档案后保存。如有预定调薪，也请逐项确认。')


def prior_plan(plans, hire, following):
    return next((p for p in reversed(plans) if p.created_at < following.created_at
                 and (hire.action == 'hire' or p.created_at > hire.created_at)), None)


def outstanding_review(plan, plans, scoped, hire, following, person, projection):
    from app.api.hr import _salary_profile_values
    expected = [_salary_profile_values(profile) for profile in scoped]
    ids = {profile.id for profile in scoped}
    if [row for row in plan.salary_profiles if row['id'] in ids] == expected:
        return None
    review = dict(plan_id=plan.id, version=plan.version, start=str(person.hire_date),
                  end=str(person.last_pay_date), concentrated_total=format(projection['concentrated_total'], '.2f'))
    review['review_token'] = signed(dict(plan_digest=plan.digest, employee_id=person.id, hire=hire.id,
        following=following.id, review=review, profiles=expected))
    if any(review in (p.prior_reviews or []) for p in plans if p.created_at > following.created_at):
        return None
    return review


async def pending_prior_reviews(db, person, year, plans, profiles):
    from app.services.payroll_tenures import terms_in_window, term_profiles
    from app.services.payroll_insurance import PayrollBasisError
    # 核对只针对有计薪重叠的原任期。不在这里补造旧计划或修复缺少的任职资料。
    reviews = []
    try:
        terms = await terms_in_window(db, person, date(year, 1, 1), date(year, 12, 31))
        for old, hire, following in terms[:-1]:
            if old.last_pay_date.strftime('%Y-%m') < following.effective_date.strftime('%Y-%m'):
                continue
            plan = prior_plan(plans, hire, following)
            if plan is None:
                continue
            scoped = term_profiles(profiles, hire, following)
            projection = year_entitlement(old, scoped, year)
            if projection['concentrated_total']:
                review = outstanding_review(plan, plans, scoped, hire, following, old, projection)
                if review:
                    reviews.append(review)
    except (PayrollBasisError, AnnualPaymentError):
        # 历史计划仍可查阅，试算时继续按原规则提示缺少的资料。
        return []
    return reviews


async def previous_annual_parts(db, employee, start, end, profiles, plans, state, legacy):
    """只把本月应结的原任期收入带入工资条。收退款和历史余额仍归原任期。"""
    from app.services.payroll_tenures import terms_in_window, term_profiles
    from app.services.payroll_insurance import PayrollBasisError
    if not state['rehire_event_id']:
        return []
    try:
        terms = await terms_in_window(db, employee, start, end)
    except PayrollBasisError as exc:
        raise AnnualPaymentError(str(exc)) from None
    parts = []
    for person, hire, following in terms[:-1]:
        scoped = term_profiles(profiles, hire, following)
        previous = next((t for t in state['prior_terms'] if t['end_event'] == following.id), None)
        projection = year_entitlement(person, scoped, start.year)
        total = projection['concentrated_total']
        paid = previous['paid'] if previous else Decimal(0)
        plan = prior_plan(plans, hire, following)
        opening = checked_opening(plan.opening_balance, start.year) if plan else None
        if opening and hire.action == 'rehire' and opening['through_period'] < str(person.hire_date)[:7]:
            opening = None
        review = None
        if total:
            from app.services.annual_opening_adoption import require_coverage
            await require_coverage(db, employee.id, start.year, opening,
                                   start=str(person.hire_date)[:7], end=str(start)[:7])
        if opening:
            from app.services.annual_opening_adoption import payroll_review
            review = await payroll_review(db, plan, opening)
            paid += Decimal(opening['paid_annual'])
        # 若原任期仍在续薪，前月已在合并工资中发出的部分也只计一次。
        records = [*state['rows'], *(row for term in state['prior_terms'] for row in term['rows'])]
        for record in records:
            if record.period.startswith(f'{start.year}-'):
                for row in record.basis['sources'].get('context', {}).get('prior_annual_parts', []):
                    if row['entry_id'] == hire.id:
                        paid += Decimal(row['amount'])
        # 原任期累计已发如有超额，保留完整依据。旧收退款单独核对，不得阻断或扣减新工资。
        amount = Decimal(0)
        if total:
            if not plan:
                raise AnnualPaymentError('原任期没有可核对的年度发放计划，请薪资专员先核对。')
            if outstanding_review(plan, plans, scoped, hire, following, person, projection):
                raise AnnualPaymentError('原任期工资标准与年度发放计划不一致，请薪资专员在另存年度计划时核对原任期的调薪和发放安排。')
            if any(str(person.hire_date)[:7] <= month <= str(person.last_pay_date)[:7]
                   and (not opening or opening['through_period'] < month) for month in legacy):
                raise AnnualPaymentError('原任期已有旧工资，请先核对原任期的年度已发金额。')
            if opening and opening['through_period'] >= str(start)[:7]:
                raise AnnualPaymentError('本期已在原任期的接续记录中，请先核对，避免重复发放。')
            if paid < total:
                amount = scheduled_amount(total, [(r['month'], Decimal(r['ratio'])) for r in plan.month_ratios],
                                          start.month, paid, leaving_month=person.last_pay_date.month
                                          if person.last_pay_date.year == start.year else None)
        parts.append(dict(start=str(max(start, person.hire_date)), end=str(min(end, person.last_pay_date)),
                          entry_id=hire.id, next_entry_id=following.id, plan_id=plan.id if plan else None,
                          projection=canonical(projection), paid=format(paid, '.2f'), amount=format(amount, '.2f'),
                          **({'opening_review': review} if review else {})))
    return parts


async def context(db,employee,period,items,*,reopening=None):
    start,end=period_bounds(period);year=start.year
    profiles=list((await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id==employee.id).order_by(SalaryProfile.id))).all())
    state=await history(db,employee.id,year)
    if state['rehire_event_id']:
        from app.models.hr import LifecycleEvent
        rehire = await db.get(LifecycleEvent, state['rehire_event_id'])
        confirmed_rehire_profiles(profiles, rehire)
        if period < state['rehire_date'][:7]:
            raise AnnualPaymentError('该月份属于原任期，请先核对原工资。')
    from app.services.annual_recovery_payroll import context_for as recovery_context
    recovery=await recovery_context(db,employee,period,ledger=state)
    reopen_refs = {}
    if reopening is not None and reopening.annual_payroll_basis is not None:
        owner = state
        if not state['rows'] and state['rehire_date'] and state['rehire_date'][:7] == period and state['prior_terms']:
            owner = state['prior_terms'][-1]
        if not owner['rows'] or owner['rows'][-1].detail_id != reopening.id or reopening.period != period:
            raise AnnualPaymentError('年度工资记录和当前明细不一致，请先核对最近一次年度发放。')
        anchor = owner['rows'][-1]
        if owner is not state:
            from app.services.payroll_reopen_annual import original_advances
            from app.models.annual_recovery import AnnualRecoveryRegistration
            # 不能把原任期尚未核清的债务或收款记录改挂到返聘后的工资。
            if (Decimal(anchor.basis['prior_carry']) or anchor.basis['sources']['context'].get('prior_advances')
                    or await db.scalar(select(AnnualRecoveryRegistration.id).where(
                        AnnualRecoveryRegistration.employee_id == employee.id,
                        AnnualRecoveryRegistration.source_id == f'annual-record:{anchor.id}'))):
                raise AnnualPaymentError('本月原工资涉及待扣款或年度收款，请薪资专员单独核对原任期款项，再办理工资调整。')
            reopen_refs['previous_term_event'] = owner['start_event']
            advances = original_advances(anchor.basis)
            if advances:
                reopen_refs['prior_advances'] = advances
        elif anchor.basis['sources']['context'].get('prior_advances'):
            reopen_refs['prior_advances'] = anchor.basis['sources']['context']['prior_advances']
        reopen_refs.update(reopen_anchor=anchor.id, reopen_activity=signed(dict(
            recovery=recovery, review_events=owner['review_events'])))
        state = await history(db, employee.id, year, before_detail=reopening)
        # 核对当时已发生的收付项目。不能把后续收退款再计入本次工资。
        from app.services.payroll_reopen_annual import retained
        _, kept = retained(reopening.annual_payroll_basis)
        recovery = kept['context'] if kept is not None else None
    if state['review_not_before'] and period<state['review_not_before']:
        raise AnnualPaymentError('本期早于待扣款核定的处理月份，请选择较晚月份')
    potential=any(p.status=='active' and p.effective_from<=date(year,12,31) and not (p.monthly_salary and p.monthly_salary>0)
        and p.annual_salary is not None and (p.annual_payout_mode=='quarterly' or (p.annual_payout_mode=='bimonthly' and Decimal(p.monthly_payout_ratio if p.monthly_payout_ratio is not None else 1)<1)) for p in profiles)
    # 原年度款已发清、返聘后改领月薪，重开时仍须核对原垫付款和已发记录。
    has_anchor = 'reopen_anchor' in reopen_refs
    if not has_anchor and recovery is None and not potential and not state['carry'] and not any(
            r.period.startswith(f'{year}-') for r in state['rows']):
        return None
    projection=year_entitlement(employee,profiles,year)
    relevant=projection['concentrated_total']>0 or state['carry']>0 or any(s['payout_mode']=='quarterly' or (s['payout_mode']=='bimonthly' and Decimal(s['monthly_ratio'])<1) for s in projection['sources'])
    from app.api.annual_payments import _state, _values
    plans,current_profiles,token=await _state(db,employee.id,year)
    old=list((await db.scalars(select(PayrollDetail.period).where(PayrollDetail.employee_id==employee.id,
        PayrollDetail.period.startswith(f'{year}-'),PayrollDetail.status.in_(['locked','adjusted']),PayrollDetail.annual_payroll_basis.is_(None)))).all())
    prior = await previous_annual_parts(db, employee, start, end, profiles, plans, state, old)
    if 'previous_term_event' in reopen_refs and not any(
            row['next_entry_id'] == owner['end_event'] for row in prior):
        raise AnnualPaymentError('找不到原工资对应的任职日期，请先核对离职和返聘记录。')
    prior_due = sum((Decimal(row['amount']) for row in prior), Decimal(0))
    if not has_anchor and not relevant and recovery is None and not prior_due:
        return None
    if projection['concentrated_total']>0 or prior_due or any('annual_payment' in collect_references(i.formula) for i in items):
        annual_item(items,'annual_payment','income','年度集中发放金额')
    if relevant or any('annual_prior_repayment' in collect_references(i.formula) for i in items):
        annual_item(items,'annual_prior_repayment','deduction','以前待扣款本期扣回')
    if recovery and (any(b['state']['status']=='open' and effective_registration(b['state'])['effective_period']<=period for b in recovery['books'])
        or any('annual_overpayment_repayment' in collect_references(i.formula) for i in items)):
        annual_item(items,'annual_overpayment_repayment','deduction','年度多发款本期扣回')
    if (recovery and payroll_returns(period,employee.id,[b['state'] for b in recovery['books']])) or any('annual_recovery_refund' in collect_references(i.formula) for i in items):
        refund_item(items)
    if state['rows'] and state['rows'][-1].period>=period:
        raise AnnualPaymentError('该员工已有本月或较晚月份的年度款采用记录，请通过调整处理，不能重复发放')
    plan=plans[-1] if plans else None
    if state['rehire_event_id'] and plan and plan.created_at <= rehire.created_at and not projection['concentrated_total']:
        plan = None
    values=[dict(id=p.id,employee_id=p.employee_id,effective_from=p.effective_from.isoformat(),
        monthly_salary=str(p.monthly_salary) if p.monthly_salary is not None else None,
        annual_salary=str(p.annual_salary) if p.annual_salary is not None else None,
        annual_payout_mode=p.annual_payout_mode,monthly_payout_ratio=str(p.monthly_payout_ratio),currency=p.currency,status=p.status) for p in current_profiles]
    if projection['concentrated_total']>0 and plan is None:
        raise AnnualPaymentError('请先在薪资档案中为该员工保存本年的年度发放计划')
    if state['rehire_event_id'] and projection['concentrated_total'] > 0 and (
            plan.created_at <= rehire.created_at or plan.salary_profiles != values):
        raise AnnualPaymentError('返聘后请薪资专员按本次任职的薪资档案重新保存年度发放计划。')
    if plan and plan.salary_profiles!=values:
        raise AnnualPaymentError('年度计划采用的薪资档案已变化，请重新核对并另存计划后再试算')
    opening=checked_opening(plan.opening_balance,year) if plan else None
    if state['rehire_date']:
        first_month = state['rehire_date'][:7]
        if period < first_month or any(old_term['rows'][-1].period >= period for old_term in state['prior_terms']):
            raise AnnualPaymentError('原任期已有工资，请先核对两段任职的工资月份。')
        old = [month for month in old if month >= first_month]
        if opening and opening['through_period'] < first_month:
            opening = None
        reopen_refs.update(rehire_event_id=state['rehire_event_id'], rehire_date=state['rehire_date'])
    from app.services.annual_opening_adoption import require_coverage
    await require_coverage(db, employee.id, year, opening,
                           start=state['rehire_date'][:7] if state['rehire_date'] else None, end=period)
    if old and (opening is None or opening['through_period']<max(old)):
        raise AnnualPaymentError('本年已有旧锁定工资，请先核对接续月份、已发年度款和待扣明细，不能按0补发')
    if opening and period<=opening['through_period']:
        raise AnnualPaymentError('本期已包含在接续核对范围，请选择较晚月份，旧月份通过调整处理')
    if opening:
        from app.services.annual_opening_adoption import payroll_review
        review = await payroll_review(db, plan, opening)
        if review:
            if state['rehire_date'] and any(m['period'] < state['rehire_date'][:7] for m in review['months']):
                raise AnnualPaymentError('本次核对含返聘前的工资，请按任职日期分开核对。')
            reopen_refs['opening_review'] = review
    if state['rows']:
        last=state['rows'][-1].basis.get('sources',{})
        if last.get('kind')!='annual-payroll-live-v1' or not isinstance(last.get('allocation'),dict):
            raise AnnualPaymentError('原年度记录缺少分项待扣来源，请先核对，不按0继续')
        outstanding=state['outstanding']
        review=state['review_state']
        if review and any(Decimal(r['recoverable'])!=Decimal(r['remaining']) for r in review['balances']):
            raise AnnualPaymentError('离职待扣款尚未全部核定，请先由HR核定减免或收回后再试算')
        opening_carry=Decimal(0)
        if opening and opening['pending_deductions'] and not any(r.basis['sources'].get('opening')==opening for r in state['rows']):
            raise AnnualPaymentError('已有连续待扣记录，新增期初待扣须通过调整核对，不能重复加入')
    else:
        outstanding=opening['pending_deductions'] if opening else []
        opening_carry=sum((Decimal(r['amount']) for r in outstanding),Decimal(0))
    if sum((Decimal(r['amount']) for r in outstanding),Decimal(0))!=state['carry']+opening_carry:
        raise AnnualPaymentError('原待扣合计与分项不一致，请先核对原工资')
    paid=state['paid']+(Decimal(opening['paid_annual']) if opening else Decimal(0))
    leave=last_pay_day(employee)
    if paid>projection['concentrated_total']:
        from app.services.annual_recovery_payroll import overpayment_acknowledged
        if not overpayment_acknowledged(recovery,year,period):
            raise AnnualPaymentError('已发年度款超过重新核定应发，请先逐月核定需收回金额，再试算后续工资')
        # 核定税前多发来源不等于已经归还，不冲减原年度已发数，也不再发一遍。
        due=Decimal(0)
    else:
        due=scheduled_amount(projection['concentrated_total'],[(r['month'],Decimal(r['ratio'])) for r in plan.month_ratios],start.month,paid,
            leaving_month=leave.month if leave and leave.year==year else None) if plan else Decimal(0)
    if prior:
        reopen_refs.update(prior_annual_parts=prior, annual_payment_total=q2(due + prior_due),
                           employment_terms=[{key: row[key] for key in ('start', 'end', 'amount')} for row in prior]
                           + [dict(start=str(max(start, employment_day(employee.hire_date))),
                                   end=str(min(end, leave or end)), amount=format(due, '.2f'))])
    if 'reopen_anchor' in reopen_refs and due != anchor.concentrated_amount:
        live = await recovery_context(db, employee, period)
        if live and any(b['state']['status'] != 'cancelled'
                        and b['state']['registration']['source_id'] == f'annual-record:{anchor.id}'
                        for b in live['books']):
            raise AnnualPaymentError('本月年度款已登记收回，金额有变化，请先核对原收款记录再重算。')
    active=sorted((p for p in profiles if p.status=='active'),key=lambda p:(p.effective_from,p.id))
    day=max(start,employment_day(employee.hire_date));last=min(end,leave) if leave else end
    regular,reference,count=Decimal(0),Decimal(0),0
    while day<=last:
        p=next((p for p in reversed(active) if p.effective_from<=day),None)
        if p is None:raise AnnualPaymentError('当月薪资时段不完整，请先核对')
        monthly=Decimal(p.monthly_salary or 0)
        if monthly>0:base=ref=monthly
        else:
            annual=Decimal(p.annual_salary or 0);ratio=Decimal(1) if p.monthly_payout_ratio is None else Decimal(p.monthly_payout_ratio)
            if p.annual_payout_mode=='quarterly':base=Decimal(0);ref=annual/12
            else:base=annual/12*(ratio if p.annual_payout_mode=='bimonthly' else 1);ref=base
        regular+=base;reference+=ref;count+=1;day+=timedelta(days=1)
    if count:
        regular, reference = q2(regular/count), q2(reference/count)
    else:
        from app.services.payroll_attendance_periods import explicitly_covers_employment
        hire = employment_day(employee.hire_date)
        if not leave or leave >= start or not await explicitly_covers_employment(db,employee,period,hire,leave):
            raise AnnualPaymentError('本期没有在职计薪日期，请核对发放期间')
        if due:
            raise AnnualPaymentError('离职月份的年度款尚未结清，请先核对离职月工资，再办理跨月考勤。')
        # 固定年度款已在原计薪月结清。跨月尾期只采用有依据的考勤项目。
        regular = reference = Decimal('0.00')
    return dict(employee_id=employee.id,period=period,year=year,plan=_values(plan)|{'id':plan.id} if plan else None,
        configuration_token=token,employment=dict(hire=str(employee.hire_date),leave=str(employee.leave_date), **({'last_pay_date':str(employee.last_pay_date)} if explicit_pay_end(employee) else {})),
        projection=canonical(projection),opening=opening,opening_carry=opening_carry,state=state,
        outstanding=outstanding,review_events=state['review_events'],recovery=recovery,concentrated_amount=due,regular_base=regular,daily_base=reference,**reopen_refs)


def fields_for(fields,ctx):
    result=fields|{'annual_payment':Decimal(0),'annual_prior_repayment':Decimal(0),'annual_overpayment_repayment':Decimal(0),'annual_recovery_refund':Decimal(0),'annual_monthly_basis':Decimal(0)}
    if ctx is None:return result
    result.update(base_salary=ctx['regular_base'],annual_payment=ctx.get('annual_payment_total',ctx['concentrated_amount']),annual_monthly_basis=ctx['daily_base'])
    result['daily_rate']=daily_rate(ctx['daily_base'],result['standard_workdays'])
    result['hourly_rate']=hourly_rate(ctx['daily_base'],result['standard_workdays'],result['daily_work_hours'])
    ot=overtime_pay(hourly=result['hourly_rate'],workday_minutes=int(result['workday_ot_minutes']),restday_minutes=int(result['restday_ot_minutes']),
        holiday_minutes=int(result['holiday_ot_minutes']),workday_rate=result['workday_ot_rate'],restday_rate=result['restday_ot_rate'],holiday_rate=result['holiday_ot_rate'])
    result.update(workday_ot_pay=ot['workday'],restday_ot_pay=ot['restday'],holiday_ot_pay=ot['holiday'],total_ot_pay=ot['total'])
    return result


async def insurance_token(db,eid):
    from app.models.insurance import EmployeeInsurance,SiPolicy,SiPolicyRate
    enrollments=list((await db.scalars(select(EmployeeInsurance).where(EmployeeInsurance.employee_id==eid).order_by(EmployeeInsurance.id))).all())
    direct=list((await db.scalars(select(SiPolicy).where(SiPolicy.id.in_([r.policy_id for r in enrollments])))).all())
    policies=list((await db.scalars(select(SiPolicy).where(SiPolicy.code.in_([p.code for p in direct])).order_by(SiPolicy.id))).all())
    rates=list((await db.scalars(select(SiPolicyRate).where(SiPolicyRate.policy_id.in_([p.id for p in policies])).order_by(SiPolicyRate.id))).all())
    def rows(values):return [canonical({c.name:getattr(r,c.name) for c in r.__table__.columns}) for r in values]
    return signed(dict(enrollments=rows(enrollments),policies=rows(policies),rates=rows(rates)))


def components(items,fields,restored,token,eid,period):
    raw = run_payroll(items, fields, tax=Decimal(0), allow_intermediate_negative_net=True)
    normal = run_payroll(items, restored, tax=Decimal(0), allow_intermediate_negative_net=True)
    normal_items={r.code:r for r in normal.items};source=[];mapping={};seen=set()
    refs={i.code:collect_references(i.formula) for i in items}
    for _ in items:
        for code in refs:
            refs[code]=set(refs[code]).union(*(refs.get(r,set()) for r in list(refs[code])))
    definitions={i.code:i for i in items}
    attendance={'actual_minutes','actual_days','attendance_factor','absent_minutes','absent_days','leave_minutes','leave_days','late_minutes','early_leave_minutes'}
    for row in raw.items:
        item=definitions[row.code]
        if item.item_type!='deduction' or item.formula.strip() in ('annual_prior_repayment','annual_overpayment_repayment') or 'annual_recovery_refund' in refs[row.code]:continue
        used=refs[row.code]&{'si_employee','hf_employee'}
        if used:
            simple=''.join(item.formula.split())
            if simple not in ('si_employee','hf_employee','si_employee+hf_employee','hf_employee+si_employee') or seen&used:
                raise AnnualPaymentError('年度工资须将个人社保、公积金按实际应缴额列为扣款，不能重复或混入其他公式')
            if row.amount!=q2(sum((fields[k] for k in used),Decimal(0))):
                raise AnnualPaymentError('个人缴费扣款与已核对缴费额不一致，请检查工资方案')
            seen|=used
            parts=[('social_insurance' if k=='si_employee' else 'housing_fund',q2(fields[k]),'个人社保' if k=='si_employee' else '个人公积金','contribution_month') for k in sorted(used)]
        elif refs[row.code]&attendance:
            delta=row.amount-normal_items[row.code].amount
            if delta<=0:continue
            if delta>row.amount:raise AnnualPaymentError('考勤扣款不能与负数补贴混在同一项目，请分别配置')
            parts=[('attendance',delta,item.name,'attendance_pre_tax' if item.taxable else 'attendance_after_tax')]
        else:continue
        for category,amount,label,treatment in parts:
            sid=f'{eid}:{period}:{row.code}:{category}'
            source.append(dict(source_id=sid,period=period,category=category,amount=format(amount,'.2f'),label=label,
                order=item.calc_order,tax_treatment=treatment,tax_source_token=token))
            mapping[sid]=row.code
    if any(fields[k]>0 and k not in seen for k in ('si_employee','hf_employee')):
        raise AnnualPaymentError('请在工资方案中完整列入个人社保、公积金扣款，未扣部分将记录为公司垫付')
    return raw,source,mapping


async def perform(db,employee,period,items,fields,restored_absence,restored_all,attendance,ctx):
    from app.services.payroll_tax_settlement import basis as tax_basis,calculate as calculate_tax
    from app.services.absence_payroll import prepare
    data,_,_,_=await tax_basis(db,employee,period)
    tax_source=signed({k:data[k] for k in ('employee_id','period','input_id','input_version','input_digest','policy_id','policy_digest')})
    absence=prepare(items,fields,restored_absence,attendance,allow_deferral=True)
    raw,current,mapping=components(items,fields,restored_all,tax_source,employee.id,period)
    current_amounts={i.code:Decimal(0) for i in items}
    for row in current:current_amounts[mapping[row['source_id']]]+=Decimal(row['amount'])
    nondeferrable=raw.deduction-sum((Decimal(r['amount']) for r in current),Decimal(0))
    refund_total=sum((Decimal(row['amount']) for row in payroll_returns(period,employee.id,[b['state'] for b in ctx['recovery']['books']])),Decimal(0)) if ctx.get('recovery') else Decimal(0)
    reserve=Decimal(0)
    for _ in range(60):
        available=q2(raw.gross_pay-nondeferrable-reserve+refund_total)
        if available<0:raise AnnualPaymentError('本期可发工资不足以承担税费或其他固定扣款，请核对历史累计和工资方案')
        recovery=None;recovery_total=Decimal(0)
        if ctx.get('recovery'):
            from app.services.annual_recovery_payroll import allocation_for
            allocation,recovery=allocation_for(period,employee.id,available,ctx['outstanding'],current,ctx['recovery'])
            recovery_total=Decimal(recovery['annual_recovery_total'])
        else:allocation=allocate_components(period,available,ctx['outstanding'],current)
        collected={sid:Decimal(0) for sid in mapping};prior=Decimal(0);pre_tax=Decimal(0)
        for entry in allocation['applied']:
            src=entry['source'];amount=Decimal(entry['applied'])
            if src['source_id'] in collected:collected[src['source_id']]=amount
            else:prior+=amount
            if src['tax_treatment']=='attendance_pre_tax':pre_tax+=amount
        overrides={}
        for item in raw.items:
            if current_amounts[item.code]:
                overrides[item.code]=item.amount-current_amounts[item.code]+sum((v for sid,v in collected.items() if mapping[sid]==item.code),Decimal(0))
        used_fields=fields|{'annual_prior_repayment':prior,'annual_overpayment_repayment':recovery_total,'annual_recovery_refund':refund_total}
        adjusted=run_payroll(items,used_fields,tax=Decimal(0),item_overrides=overrides)
        reduction=min(adjusted.gross_pay,adjusted.taxable_income,pre_tax)
        adjusted=replace(adjusted,taxable_income=adjusted.taxable_income-reduction)
        adjustment=dict(result=dict(tax_income_reduction=format(reduction,'.2f')))
        tax,tax_snapshot=await calculate_tax(db,employee,period,adjusted,annual_adjustment=adjustment)
        if tax==reserve:break
        reserve=tax
    else:raise AnnualPaymentError('本期扣回与个税未能完成核对，请先检查工资方案')
    summary=replace(adjusted,tax=tax,net_pay=adjusted.net_pay-tax)
    if summary.net_pay!=Decimal(allocation['remaining_pay']):
        raise AnnualPaymentError('扣回金额受到其他收入或扣款公式影响，请先核对工资方案中的项目依赖')
    sources=canonical(dict(kind='annual-payroll-live-v1',context={k:v for k,v in ctx.items() if k not in ('state','outstanding')},
        opening=ctx['opening'],opening_carry=ctx['opening_carry'],allocation=allocation,
        fields=fields,restored_absence=restored_absence,restored_all=restored_all,
        items=[asdict(i) for i in items],absence=absence,tax_adjustment=adjustment,
        insurance_token=await insurance_token(db,employee.id),result=summary.to_dict()))
    if recovery is not None:sources['recovery']=recovery
    proof=basis(employee.id,period,concentrated_amount=ctx['concentrated_amount'],available_pay=available-recovery_total,
        incurred=sum((Decimal(r['amount']) for r in current),Decimal(0)),prior_carry=ctx['state']['carry']+ctx['opening_carry'],
        previous=ctx['state']['previous'],sources=sources)
    if proof['settlement']['applied']!=allocation['applied_total'] or proof['settlement']['carry']!=allocation['carry_total']:
        raise AnnualPaymentError('本期扣回合计与分项不一致，请重新核对')
    return summary,proof,absence,tax_snapshot


async def validate(db,task,detail):
    from app.models.payroll import SalaryItem as ItemRow
    from app.models.system import Employee
    from app.services.payroll_rate_segments import apply_segments
    employee=await db.get(Employee,detail.employee_id)
    rows=list((await db.scalars(select(ItemRow).where(ItemRow.scheme_id==task.scheme_id).order_by(ItemRow.calc_order,ItemRow.code)
        .execution_options(populate_existing=True))).all())
    items=[SalaryItem(code=r.code,name=r.name,formula=r.formula,item_type=r.item_type,calc_order=r.calc_order,taxable=r.taxable,allow_negative=r.allow_negative) for r in rows]
    ctx=await context(db,employee,task.period,items)
    proof=detail.annual_payroll_basis
    if ctx is None:
        if proof is not None:raise AnnualPaymentError('年度工资配置已变化，请重新试算')
        return
    check_basis(proof)
    try:
        source=proof['sources']
        fields={k:Decimal(v) for k,v in source['fields'].items()}
        restored={k:Decimal(v) for k,v in source['restored_absence'].items()}
        all_fields={k:Decimal(v) for k,v in source['restored_all'].items()}
        inputs = [
            apply_segments(fields_for(value, ctx), detail.salary_rate_basis,
                           explicit_period=detail.attendance_period_basis is not None,
                           attendance_restoration=restoration)
            for value, restoration in ((fields, 'actual'), (restored, 'absence'), (all_fields, 'normal'))
        ]
        current,rebuilt,absence,tax_snapshot=await perform(db,employee,task.period,items,*inputs,detail.attendance_snapshot,ctx)
        if rebuilt!=proof or absence!=detail.absence_payroll_basis or tax_snapshot!=detail.tax_snapshot:raise ValueError()
        for key in ['gross_pay','si_employee','hf_employee','taxable_income','tax','net_pay']:
            if getattr(detail,key)!=getattr(current,key):raise ValueError()
        actual=list((await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id==detail.id))).all())
        expected={i.code:i for i in current.items}
        if len(actual)!=len(expected) or len({r.item_code for r in actual})!=len(actual):raise ValueError()
        for row in actual:
            item=expected[row.item_code]
            if (row.amount,row.item_type,row.formula_used,row.item_name)!=(item.amount,item.item_type,item.formula,item.name):raise ValueError()
    except (KeyError,TypeError,ValueError,ArithmeticError) as exc:
        if isinstance(exc,AnnualPaymentError):raise
        raise AnnualPaymentError('年度款、扣回或工资明细依据已变化，请重新试算后再锁定') from None


def explanation(detail):
    proof=detail.annual_payroll_basis
    if not isinstance(proof,dict):return None
    try:
        check_basis(proof)
        src=proof['sources'];allocation=src['allocation']
        if src.get('kind')!='annual-payroll-live-v1':raise ValueError()
    except (ValueError,KeyError,TypeError):return dict(message='年度发放依据待核对，请联系HR')
    result=dict(period=detail.period,concentrated_amount=proof['concentrated_amount'],regular_monthly_base=src['context']['regular_base'],
        daily_monthly_base=src['context']['daily_base'],applied_total=allocation['applied_total'],carry_total=allocation['carry_total'],
        applied=allocation['applied'],outstanding=allocation['outstanding'],
        message='本期按年度计划计入集中款。个人缴费垫付款及考勤待扣款按来源扣回，未扣余额继续保留；已锁定工资保留当时的依据。')

    if src['context'].get('prior_advances'):
        result['prior_advances'] = [dict(category=a['category'], amount=a['amount'])
                                    for a in src['context']['prior_advances']]
    if 'employment_terms' in src['context']:
        result.update(employment_terms=src['context']['employment_terms'],
                      concentrated_amount=src['context']['annual_payment_total'])
    recovery = src.get('recovery') or src.get('retained_recovery')
    if isinstance(recovery,dict):
        collected={r['record_id']:r for r in recovery['annual_recoveries']}
        remaining=sum((Decimal(b['state']['balance']['remaining'])-Decimal(collected.get(b['record_id'],{}).get('applied','0'))
            for b in recovery['context']['books'] if b['state']['status']!='cancelled'),Decimal(0))
        result.update(recovery_total=recovery['annual_recovery_total'],recovery_remaining=format(remaining,'.2f'),
            recoveries=[{k:r[k] for k in ('original_period','applied','remaining_after')} for r in recovery['annual_recoveries']],
            message='原待扣款与年度多发款按原月份先后扣回，同月原待扣款在先。工资实际扣回和工资外归还分别留存，原工资、税款及缴费依据保留。')
        if 'annual_refunds' in recovery:
            refunded={r['record_id']:r for r in recovery['annual_refunds']}
            pending=sum((Decimal(b['state']['balance'].get('refund_due','0'))-Decimal(refunded.get(b['record_id'],{}).get('amount','0')) for b in recovery['context']['books'] if b['state']['status']!='cancelled'),Decimal(0))
            result.update(annual_refund_total=recovery['annual_refund_total'],annual_refund_remaining=format(pending,'.2f'),
                annual_refunds=[{k:r[k] for k in ('original_period','amount','refund_after')} for r in recovery['annual_refunds']])
    if 'reopened_from' in src:
        result.update(message='本期工资和待扣余额已重新计算，原来已扣回和已退还的款项保留。实际差额请由薪资专员核对。')
    if any(Decimal(part['paid']) > Decimal(part['projection']['concentrated_total'])
           for part in src['context'].get('prior_annual_parts', [])):
        result['message'] += ' 原任期年度款已发金额高于应发金额，收退款由薪资专员单独核对，不从返聘工资扣回。'
    return result
