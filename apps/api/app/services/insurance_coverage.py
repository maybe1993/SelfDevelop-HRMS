"""按工资所属月份分别查五险和公积金；从未办理分项变更时沿用原参保区间。"""
import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal
import re

from sqlalchemy import select

from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.insurance_change import InsuranceMonthlyChange as Change, InsuranceMonthlyComponent as Component
from app.services.insurance import InsuranceConfigError, REQUIRED_KINDS, assemble_policy, pick_policy
from app.services.payroll_insurance import InsuranceRuleError, clamp_base, compute_insurance


PARTS = ('si', 'hf')
NAMES = {'si':'社保', 'hf':'公积金'}


def month_end(period):
    if not isinstance(period, str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', period):
        raise InsuranceConfigError('请选择完整的生效月份，例如 2027-03。')
    year, month = map(int, period.split('-'))
    if not 1 <= year <= 9999:
        raise InsuranceConfigError('生效月份中的年份无效，请重新选择。')
    return date(year, month, calendar.monthrange(year, month)[1])


async def coverage_sources(db, employee_ids, on_date):
    ids = set(employee_ids)
    legacy = defaultdict(list)
    selected = defaultdict(dict)
    if not ids:
        return legacy, selected
    for row in (await db.scalars(select(EmployeeInsurance).where(EmployeeInsurance.employee_id.in_(ids),
            EmployeeInsurance.status == 'active', EmployeeInsurance.effective_from <= on_date,
            EmployeeInsurance.effective_to.is_(None) | (EmployeeInsurance.effective_to > on_date)))).all():
        legacy[row.employee_id].append(row)
    query = (select(Change.employee_id, Component).join(Component, Component.change_id == Change.id)
             .where(Change.employee_id.in_(ids), Change.effective_month <= on_date.isoformat()[:7])
             .order_by(Change.effective_month, Change.id))
    for eid, component in (await db.execute(query)).all():
        selected[eid][component.component] = component
    return legacy, selected


async def coverage_data(db, employee_ids, on_date):
    ids = set(employee_ids)
    if not ids:
        return {}
    legacy, selected = await coverage_sources(db, ids, on_date)
    policies = {p.id:p for p in (await db.scalars(select(SiPolicy).order_by(SiPolicy.id))).all()}
    policies_by_code = defaultdict(list)
    for policy in policies.values():
        policies_by_code[policy.code].append(policy)
    rates = defaultdict(list)
    for rate in (await db.scalars(select(SiPolicyRate).order_by(SiPolicyRate.id))).all():
        rates[rate.policy_id].append(rate)
    result = {}
    for eid in ids:
        old = legacy[eid]
        groups = {}
        for part in PARTS:
            entry = selected[eid].get(part)
            row = entry or (old[0] if len(old) == 1 else None)
            status = entry.status if entry else ('active' if row is not None else 'missing')
            source = policies.get(row.policy_id) if row is not None else None
            current = pick_policy(policies_by_code[source.code], on_date) if source else None
            group = {'status':status, 'policy_id':current.id if current else None,
                     'policy_name':current.name if current else None, 'declared_base':str(row.declared_base)
                     if row is not None and row.declared_base is not None else None,
                     'change_id':entry.change_id if entry is not None else None,
                     'base_used':None, 'employee':None, 'employer':None, 'items':{}}
            groups[part] = group
            kinds = [kind for kind in REQUIRED_KINDS if (kind == 'housing') == (part == 'hf')]
            if status == 'stopped':
                group.update(employee='0.00',employer='0.00',items={
                    kind+'_'+payer:'0.00' for kind in kinds for payer in ('employee','employer')})
            elif not row or not current:
                group['problem'] = (f'{NAMES[part]}有多段参保记录重叠，请先核对。' if not entry and len(old)>1
                                    else f'{NAMES[part]}缺少有效的参保记录或政策，请先核对。')
            else:
                group_rates = [r for r in rates[current.id] if r.kind in kinds]
                if {r.kind for r in group_rates} != set(kinds):
                    group['problem'] = f'{NAMES[part]}的险种费率不齐，请先核对政策。'
                    continue
                try:
                    policy = assemble_policy(current, group_rates)
                    calculated = compute_insurance(policy, row.declared_base)
                    bases = {clamp_base(row.declared_base, r) for r in policy.rates}
                except (ValueError, ArithmeticError, InsuranceRuleError):
                    group['problem'] = f'{NAMES[part]}的费率或基数需要核对。'
                    continue
                group.update(base_used=str(calculated.base_used) if len(bases)==1 else None,
                             employee=str(calculated.employee_total), employer=str(calculated.employer_total),
                             items={k:str(v) for k,v in calculated.items.items()})
        result[eid] = groups
    return result


def amounts(groups):
    for part in PARTS:
        if 'problem' in groups[part]:
            raise InsuranceConfigError(groups[part]['problem'])
    si, hf = groups['si'], groups['hf']
    basis = {part:groups[part]['change_id'] for part in PARTS}
    return dict(si_base=si['declared_base'] if si['status']=='active' else '0.00',
                hf_base=hf['declared_base'] if hf['status']=='active' else '0.00',
                si_employee=si['employee'], si_employer=si['employer'], hf_employee=hf['employee'], hf_employer=hf['employer'],
                employee_total=str(Decimal(si['employee'])+Decimal(hf['employee'])),
                employer_total=str(Decimal(si['employer'])+Decimal(hf['employer'])),
                policy_name='、'.join(dict.fromkeys(v['policy_name'] for v in (si,hf) if v['policy_name'])) or '已停缴',
                base_used=hf['base_used'] if si['base_used']==hf['base_used'] else None,
                items={**si['items'], **hf['items']}, basis=basis if any(basis.values()) else None)


async def monthly_contributions(db, employee_ids, on_date):
    return {eid:amounts(groups) for eid,groups in (await coverage_data(db, employee_ids, on_date)).items()}
