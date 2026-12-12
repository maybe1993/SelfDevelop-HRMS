"""年薪工资重算沿用已发生的收退款，只调整本期工资和以后接续的余额。"""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from hmac import compare_digest
from types import SimpleNamespace

from sqlalchemy import select

from app.models.payroll import PayrollCurrentDetail, PayrollDetail
from app.models.payroll_reopen import PayrollReopenRevision as Revision
from app.models.payroll_reopen_trial import PayrollReopenTrial as Trial
from app.services.annual_payment_projection import AnnualPaymentError
from app.services.annual_payment_ledger import check_basis, signed
from app.services.annual_deduction_components import allocate_components
from app.services.payroll_tax_settlement import money_text


ERROR = '年度工资修订与原工资或收退款记录对不上，请由薪资专员核对。'


def retained(proof):
    """已发生的往期扣款、年度扣回和退款始终按原笔保留。"""
    source = proof['sources']
    prior = [entry for entry in source['allocation']['applied'] if entry['source']['period'] < proof['period']]
    recovery = source.get('recovery') or source.get('retained_recovery')
    return prior, recovery


def original_advances(proof):
    """按原工资锁定时实际垫付额列示。后续收回或减免只影响原任期余额。"""
    pending = proof['sources']['allocation']['outstanding']
    if any(line['period'] != proof['period'] or line['category'] not in ('social_insurance', 'housing_fund')
           for line in pending):
        raise AnnualPaymentError('原工资还有其他待扣款，请薪资专员先核对原任期的扣款明细。')
    return [{k: line[k] for k in ('source_id', 'category', 'amount')} for line in pending]


def separate_advances(ctx, current, mapping):
    """缴费基数和当月应缴全额保留。只有原来未垫付的部分参与本次工资扣款。"""
    excluded = {}
    for advance in ctx.get('prior_advances', []):
        amount = Decimal(advance['amount'])
        matching = [line for line in current if line['category'] == advance['category']]
        if len(matching) != 1 or not 0 < amount <= Decimal(matching[0]['amount']):
            raise AnnualPaymentError('本月个人缴费与原任期垫付款对不上，请薪资专员核对缴费明细。')
        line = matching[0]
        code = mapping[line['source_id']]
        excluded[code] = excluded.get(code, Decimal(0)) + amount
        line['amount'] = money_text(Decimal(line['amount']) - amount)
        # 同月同一缴费项目再次出现差额时，原垫付的收款凭据只归原项目。
        line['source_id'] += ':rehire'
        mapping[line['source_id']] = code
    return excluded


async def effective_rows(db, rows, *, archives=None):
    """保留年度登记的原编号。只为本次读取生成有效版本，不修改旧工资和收退款凭据。"""
    if not rows:
        return rows
    employee_id = rows[0][0].employee_id
    tasks = {detail.task_id for _, detail, _ in rows}
    current = dict((await db.execute(select(PayrollCurrentDetail.task_id, PayrollCurrentDetail.detail_id)
        .where(PayrollCurrentDetail.employee_id == employee_id, PayrollCurrentDetail.task_id.in_(tasks)))).all())
    versions = (await db.execute(select(Revision, Trial, PayrollDetail)
        .select_from(Revision).join(PayrollDetail, PayrollDetail.id == Revision.replacement_detail_id)
        .outerjoin(Trial, Trial.id == Revision.saved_trial_id)
        .where(PayrollDetail.employee_id == employee_id, PayrollDetail.task_id.in_(tasks),
               Revision.review_status == 'locked').order_by(Revision.revision_no)
        .execution_options(populate_existing=True))).all()
    output = []
    for row, first, task in rows:
        detail = first
        recovery_digest = row.digest
        chain = [(r, t, d) for r, t, d in versions if d.task_id == first.task_id]
        if not chain:
            if current.get(first.task_id) != first.id:
                raise AnnualPaymentError(ERROR)
            output.append((row, first, task))
            continue
        try:
            original = row.basis
            check_basis(original)
            if (first.annual_payroll_basis != original or original['digest'] != row.digest
                    or Decimal(original['sources']['result']['net_pay']) != first.net_pay
                    or first.employee_id != employee_id or first.period != row.period
                    or first.status not in ('locked', 'adjusted') or first.revision_no != 1
                    or Decimal(original['concentrated_amount']) != row.concentrated_amount
                    or Decimal(original['incurred_deductions']) != row.incurred_deductions
                    or Decimal(original['settlement']['applied']) != row.applied_deductions
                    or Decimal(original['settlement']['carry']) != row.carry_balance):
                raise ValueError
            for revision, trial, next_detail in chain:
                proof = next_detail.annual_payroll_basis
                check_basis(proof)
                snapshot = trial.snapshot
                context = proof['sources']['context']
                before_context = detail.annual_payroll_basis['sources']['context']
                former = before_context.get('rehire_event_id', 0)
                current_term = context.get('rehire_event_id', 0)
                if current_term != former:
                    if (current_term <= former or context.get('previous_term_event') != former
                            or context['rehire_date'][:7] != row.period or proof['previous']
                            or context['reopen_anchor'] != row.id or not context['prior_annual_parts']
                            or context['prior_annual_parts'][-1]['next_entry_id'] != current_term):
                        raise ValueError
                    advances = original_advances(detail.annual_payroll_basis)
                    if context.get('prior_advances', []) != advances:
                        raise ValueError
                    if advances and archives is not None:
                        if former in archives or before_context.get('prior_advances'):
                            raise AnnualPaymentError('同月有多次返聘垫付，请薪资专员核对各段任职和原收款。')
                        old = detail.annual_payroll_basis
                        sealed = SimpleNamespace(id=row.id, employee_id=employee_id, period=row.period,
                            detail_id=detail.id, digest=old['digest'], basis=old,
                            concentrated_amount=Decimal(old['concentrated_amount']),
                            incurred_deductions=Decimal(old['incurred_deductions']),
                            applied_deductions=Decimal(old['settlement']['applied']),
                            carry_balance=Decimal(old['settlement']['carry']))
                        archives[former] = (sealed, detail, task)
                elif (proof['previous'] != detail.annual_payroll_basis['previous']
                      or context.get('prior_advances') != before_context.get('prior_advances')):
                    raise ValueError
                if (revision.original_detail_id != detail.id or next_detail.original_detail_id != detail.id
                        or revision.revision_no != detail.revision_no + 1 or next_detail.revision_no != revision.revision_no
                        or next_detail.period != row.period or next_detail.status not in ('locked', 'adjusted')
                        or next_detail.locked_at != revision.locked_at
                        or trial.revision_id != revision.id or snapshot['revision_id'] != revision.id
                        or not compare_digest(signed(snapshot), trial.calculation_ref)
                        or snapshot['task_id'] != task.id or snapshot['summary']['original_detail_id'] != detail.id
                        or snapshot['summary']['employee_id'] != employee_id
                        or snapshot['calculation']['annual_basis'] != proof
                        or proof['sources']['reopened_from'] != detail.annual_payroll_basis['digest']
                        or proof['employee_id'] != employee_id or proof['period'] != row.period
                        or retained(proof) != retained(original)
                        or any(Decimal(proof['sources']['result'][k]) != getattr(next_detail, k)
                               for k in ('gross_pay', 'net_pay', 'tax', 'taxable_income', 'si_employee', 'hf_employee'))):
                    raise ValueError
                # 只有集中发放金额变化才更换年度多发款的来源。个税或当期缴费变化不重记原收付。
                if Decimal(proof['concentrated_amount']) != Decimal(detail.annual_payroll_basis['concentrated_amount']):
                    recovery_digest = proof['digest']
                detail = next_detail
            if detail.id != current.get(first.task_id):
                raise ValueError
            effective = SimpleNamespace(id=row.id, employee_id=row.employee_id, period=row.period,
                detail_id=detail.id, digest=proof['digest'], recovery_digest=recovery_digest, basis=proof, created_by=row.created_by,
                concentrated_amount=Decimal(proof['concentrated_amount']),
                incurred_deductions=Decimal(proof['incurred_deductions']),
                applied_deductions=Decimal(proof['settlement']['applied']),
                carry_balance=Decimal(proof['settlement']['carry']))
            output.append((effective, detail, task))
        except (TypeError, KeyError, ValueError, AttributeError, ArithmeticError):
            raise AnnualPaymentError(ERROR) from None
    return output


def frozen_allocations(original, available, outstanding, current):
    prior, recovery = retained(original)
    if {r['source']['source_id']: r['source'] for r in prior} != {r['source_id']: r for r in outstanding}:
        raise AnnualPaymentError(ERROR)
    prior_used = sum((Decimal(r['applied']) for r in prior), Decimal(0))
    recovery_used = Decimal((recovery or {}).get('annual_recovery_total', '0'))
    free = available - prior_used - recovery_used
    if free < 0:
        raise AnnualPaymentError('新版工资不足以保留已扣回金额，请先核对收退款，再办理差额。')
    allocated = allocate_components(original['period'], free, [], current)
    left = [dict(r['source'], amount=money_text(Decimal(r['source']['amount']) - Decimal(r['applied'])))
            for r in prior if Decimal(r['source']['amount']) > Decimal(r['applied'])]
    allocated['applied'] = prior + allocated['applied']
    allocated['outstanding'] = left + allocated['outstanding']
    allocated['applied_total'] = money_text(prior_used + Decimal(allocated['applied_total']))
    allocated['carry_total'] = money_text(sum((Decimal(r['amount']) for r in allocated['outstanding']), Decimal(0)))
    return allocated, recovery_used


def annual_settlement(available, incurred, prior, sources):
    """本次试算已扣的往期金额固定。允许新版多出的工资留给员工，旧余额按原笔接续。"""
    from app.services.annual_payment_projection import settle_deductions
    allocation = sources['allocation']
    period = sources['context']['period']
    old = [row for row in allocation['applied'] if row['source']['period'] < period]
    applied = sum((Decimal(r['applied']) for r in old), Decimal(0))
    if (sum((Decimal(r['source']['amount']) for r in old), Decimal(0)) != prior
            or any(not 0 <= Decimal(r['applied']) <= Decimal(r['source']['amount']) for r in old)):
        raise AnnualPaymentError(ERROR)
    value = settle_deductions(available-applied, incurred, Decimal(0))
    value.update(prior_applied=applied, applied=value['applied']+applied, carry=value['carry']+prior-applied)
    if (value['applied'] != Decimal(allocation['applied_total']) or value['carry'] != Decimal(allocation['carry_total'])
            or value['remaining_pay'] != Decimal(allocation['remaining_pay'])):
        raise AnnualPaymentError(ERROR)
    return value


async def project_annual(db, original, items, fields, restored, attendance, normal, ctx):
    """采用原工资封存的个税资料，按新工资重新核算本期扣款能力。"""
    from dataclasses import asdict
    from app.services import payroll_reopen_tax as sealed
    from app.services.absence_payroll import prepare
    from app.services.annual_payment_ledger import basis
    from app.services.annual_payroll import canonical, components, insurance_token
    from app.services.payroll_calc import q2, run_payroll
    from app.services.payroll_reopen_tax_projection import project_payroll_reopen_tax
    from app.services.payroll_tax_settlement import BALANCES
    from app.services.payroll_reopen_regular_trial import RegularReopenTrial

    eid, period = original.employee_id, original.period
    proof_before = original.annual_payroll_basis
    if not proof_before or not normal or ctx['employee_id'] != eid or ctx['period'] != period:
        raise AnnualPaymentError(ERROR)
    if Decimal(proof_before['sources']['result']['net_pay']) != original.net_pay:
        raise AnnualPaymentError(ERROR)
    _, recovery = retained(proof_before)
    refund = Decimal((recovery or {}).get('annual_refund_total', '0'))
    snapshot = deepcopy(original.tax_snapshot)
    token = signed({k: snapshot[k] for k in ('employee_id','period','input_id','input_version',
                                             'input_digest','policy_id','policy_digest')})
    absence = prepare(items, fields, restored, attendance, allow_deferral=True)
    raw, current, mapping = components(items, fields, normal, token, eid, period)
    excluded = separate_advances(ctx, current, mapping)
    incurred = sum((Decimal(r['amount']) for r in current), Decimal(0))
    fixed = raw.deduction - incurred - sum(excluded.values(), Decimal(0))
    prior = ctx['state']['carry'] + ctx['opening_carry']
    insurance = await insurance_token(db, eid)
    reserve = Decimal(0)
    for _ in range(60):
        available = q2(raw.gross_pay - fixed - reserve + refund)
        allocation, collected = frozen_allocations(proof_before, available, ctx['outstanding'], current)
        deferred = dict(excluded)
        previous, pre_tax = Decimal(0), Decimal(0)
        for entry in allocation['applied']:
            source = entry['source']
            paid = Decimal(entry['applied'])
            if source['period'] == period:
                code = mapping[source['source_id']]
                deferred[code] = deferred.get(code, Decimal(0)) + Decimal(source['amount']) - paid
            else:
                previous += paid
            if source['tax_treatment'] == 'attendance_pre_tax':
                pre_tax += paid
        overrides = {i.code: i.amount - deferred[i.code] for i in raw.items if i.code in deferred}
        final_fields = dict(fields, annual_prior_repayment=previous, annual_overpayment_repayment=collected,
                            annual_recovery_refund=refund)
        adjusted = run_payroll(items, final_fields, tax=Decimal(0), item_overrides=overrides)
        reduction = min(adjusted.gross_pay, adjusted.taxable_income, pre_tax)
        summary = replace(adjusted, taxable_income=adjusted.taxable_income - reduction,
                          tax=reserve, net_pay=adjusted.net_pay - reserve)
        if summary.net_pay != Decimal(allocation['remaining_pay']):
            raise AnnualPaymentError('新版工资与原收退款合计不一致，请先核对工资方案。')
        sources = canonical(dict(kind='annual-payroll-live-v1', reopened_from=proof_before['digest'],
            context={k:v for k,v in ctx.items() if k not in ('state','outstanding')},
            opening=ctx['opening'], opening_carry=ctx['opening_carry'], allocation=allocation,
            fields=fields, restored_absence=restored, restored_all=normal, items=[asdict(i) for i in items],
            absence=absence, tax_adjustment=dict(result=dict(tax_income_reduction=money_text(reduction))),
            insurance_token=insurance, result=summary.to_dict(), retained_recovery=recovery))
        proof = basis(eid, period, concentrated_amount=ctx['concentrated_amount'],
            available_pay=available-collected, incurred=incurred, prior_carry=prior,
            previous=ctx['state']['previous'], sources=sources)
        snapshot['annual_wage_adjustment'] = dict(amount=money_text(reduction),
            payroll_gross=money_text(summary.gross_pay), tax_income=money_text(summary.gross_pay-reduction))
        draft = PayrollDetail(original_detail_id=original.id, task_id=original.task_id, status='draft',
            employee_id=eid, period=period, attendance_snapshot=deepcopy(attendance),
            absence_payroll_basis=absence, annual_payroll_basis=proof, gross_pay=summary.gross_pay,
            taxable_income=summary.taxable_income, si_employee=summary.si_employee, hf_employee=summary.hf_employee,
            tax=summary.tax, net_pay=summary.net_pay, tax_snapshot=snapshot)
        projected = await project_payroll_reopen_tax(db, original.id, draft)
        if reserve == projected.months[0].projected_tax:
            break
        reserve = projected.months[0].projected_tax
    else:
        raise AnnualPaymentError('新版工资的个税和扣款暂时无法核对，请先检查工资方案。')
    # 原月之后单独核定、减免或归还的款项按原顺序接续，金额不足以承接时拒绝重锁。
    from app.models.annual_payment import AnnualBalanceEvent
    from app.services.annual_balance_store import replay
    anchor = SimpleNamespace(period=period, basis=proof, applied_deductions=Decimal(proof['settlement']['applied']),
                             carry_balance=Decimal(proof['settlement']['carry']))
    events = list((await db.scalars(select(AnnualBalanceEvent).where(
        AnnualBalanceEvent.employee_id == eid, AnnualBalanceEvent.anchor_id == ctx['reopen_anchor']
    ).order_by(AnnualBalanceEvent.version))).all())
    old_sources = {line['source_id'] for line in ctx.get('prior_advances', [])}
    replay(eid, anchor, [e for e in events if e.event['source_id'] not in old_sources],
           previous=ctx['state']['balance_state'])
    month = sealed._month(period)
    inputs, policy = await sealed._sealed_tax_settings(db, original, month)
    entry = next(e for e in projected.sealed_year_entries if e['effective_detail_id'] == original.id)
    if 'history_version' in projected.current_ledger.basis:
        snapshot['opening'] = {**entry['opening'], 'months_paid': entry['opening_months_paid']}
        snapshot['ledger_before'] = dict(id=projected.current_ledger.id, version=projected.current_ledger.version,
            basis=projected.current_ledger.basis, months_paid=projected.current_ledger.months_paid,
            values={key:money_text(value) for key,value in projected.current_ledger.values.items()})
    tax = sealed._rebuild_tax(draft, month.year, projected.months[0].projected_opening, inputs, policy)
    if tax.month_tax != reserve:
        raise AnnualPaymentError(ERROR)
    snapshot.update(month_tax=money_text(tax.month_tax),
                    explanation={key:money_text(value) for key,value in tax.to_dict().items()},
                    after={key:money_text(getattr(tax.ledger_after, key)) for key in BALANCES})
    calculation = dict(items=sources['items'], fields=sources['fields'], restored_fields=sources['restored_absence'],
                       annual_basis=proof)
    return RegularReopenTrial(draft, summary, projected, calculation, original.net_pay)
