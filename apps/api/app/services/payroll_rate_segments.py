"""普通月薪按各段排班工作日分摊，加班采用发生日的计薪标准。"""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.employment_dates import employment_day
from app.models.attendance import DailyAttendance
from app.models.hr import SalaryProfile
from app.models.system import Employee
from app.services.payroll_employment import attendance_rows, last_pay_day
from app.services.payroll_inputs import aggregate_attendance
from app.services.payroll_dst_attendance import POLICY as FIXED_ATTENDANCE_POLICY
from app.services.payroll_basis import OVERTIME_MULTIPLIERS
from app.services.payroll_overtime_compensation import SCENES, check_records, compensation
from app.services.payroll_insurance import PayrollBasisError, daily_rate, hourly_rate, q2


def reference_rate(profile):
    """年薪集中发放独立于加班费；比例月发采用已设定的比例。"""
    if profile.monthly_salary is not None and (profile.monthly_salary > 0 or not profile.annual_salary):
        return Decimal(profile.monthly_salary)
    rate = Decimal(profile.annual_salary or 0) / 12
    if profile.annual_payout_mode == 'bimonthly' and profile.monthly_payout_ratio is not None:
        rate *= profile.monthly_payout_ratio
    return rate


def salary_basis(employee, profiles, rows, start, end, *, pay_month=None):
    pay_end = last_pay_day(employee)
    fixed_tail = (pay_month is not None and pay_end is not None and start <= pay_end <= end
                  and pay_end < date.fromisoformat(pay_month + '-01'))
    if employee.hire_date:
        start = max(start, employment_day(employee.hire_date))
    end = min(end, last_pay_day(employee) or end)
    if start > end:
        return None
    ordered = sorted((p for p in profiles if p.status == 'active' and p.effective_from <= end),
                     key=lambda p: (p.effective_from, p.id))
    # 同日有多份档案时沿用原试算选择最后保存一份的规则。
    by_day = {max(start, p.effective_from): p for p in ordered}
    if not by_day or min(by_day) > start:
        raise PayrollBasisError('计薪期间开始时没有已生效的工资标准，请先按劳动合同核对薪资档案和生效日期。')
    periods = []
    for day, profile in by_day.items():
        periods.append({'start': day.isoformat(), 'profile_id': profile.id,
                        'monthly': str(profile.monthly_salary) if profile.monthly_salary is not None else None,
                        'annual': str(profile.annual_salary) if profile.annual_salary is not None else None,
                        'reference': str(reference_rate(profile)), 'workdays': 0,
                        'workday_ot': 0, 'restday_ot': 0, 'holiday_ot': 0})
    actual_rows = sorted((r for r in attendance_rows(employee,rows) if start <= r.work_date <= end),
                         key=lambda r:r.work_date)
    position = 0
    choices = []
    daily_compensations = []
    fixed_days = []
    for row in actual_rows:
        day = row.work_date.isoformat()
        if day < periods[0]['start']:
            raise PayrollBasisError('有考勤日期尚无生效的工资标准，请先核对薪资档案。')
        while position + 1 < len(periods) and periods[position+1]['start'] <= day:
            position += 1
        segment = periods[position]
        choice = compensation(row)
        if choice:
            choices.append({**choice, 'profile_id': segment['profile_id']})
        for kind in SCENES:
            minutes = getattr(row, kind+'_ot_minutes') or 0
            if minutes:
                mode = choice['pay_mode'] if choice else 'ot_pay'
                daily_compensations.append(dict(day=day,scene=kind,pay_mode=mode,effective_minutes=minutes))
        daily = aggregate_attendance([row])
        if daily.fixed_salary is not None:
            fixed_days.append(dict(day=day, minutes=str(daily.fixed_salary.minutes), days=str(daily.fixed_salary.days)))
        segment['workdays'] += daily.scheduled_days
        for kind in ('workday', 'restday', 'holiday'):
            segment[kind+'_ot'] += getattr(daily,kind+'_ot_minutes')
    result = {'version': 1, 'through': end.isoformat(), 'segments': periods,
              'overtime_days': daily_compensations}
    if fixed_days:
        result['fixed_salary_attendance'] = dict(policy=FIXED_ATTENDANCE_POLICY, days=fixed_days)
    if fixed_tail and all(s['monthly'] is not None and (Decimal(s['monthly']) > 0 or
                          not Decimal(s['annual'] or 0)) for s in periods):
        total = sum(Decimal(s['monthly']) * s['workdays'] for s in periods)
        result['fixed_tail_pay'] = str(q2(total / Decimal('21.75')))
    if choices:
        result['overtime_compensation'] = choices
    return result


def used_overtime_rates(basis):
    if not basis or not basis.get('overtime_compensation'):
        return {}
    choices = basis['overtime_compensation']
    result = {}
    for kind in SCENES:
        paid = [entry for entry in choices if entry['scene'] == kind and entry['pay_mode'] == 'ot_pay'
                and entry['effective_minutes'] > 0]
        rates = {Decimal(entry['ratio']) for entry in paid}
        total = sum(seg[kind+'_ot'] for seg in basis['segments'])
        if total > sum(entry['effective_minutes'] for entry in paid):
            rates.add(OVERTIME_MULTIPLIERS[kind])
        result[kind] = rates
    return result


def check_formula_rates(employee, rates, items):
    from app.services.payroll_calc import collect_references
    from app.services.expr import ExpressionError
    labels = {'workday':'工作日', 'restday':'休息日', 'holiday':'法定节假日'}
    ambiguous = [kind for kind, values in rates.items() if len(values) > 1]
    if not ambiguous:
        return
    try:
        used = set().union(*(collect_references(item.formula) for item in items))
    except ExpressionError:
        raise PayrollBasisError('工资方案的公式无法核对，请先检查公式。') from None
    for kind in ambiguous:
        if kind+'_ot_rate' in used:
            scene = labels[kind]
            raise PayrollBasisError(f'员工「{employee.name}」本期{scene}加班采用了多个付费倍率。'
                                    f'请把工资项目中的“{scene}加班倍率”改为使用逐日算好的“{scene}加班费”，再重新试算。')


def apply_segments(fields, basis, *, explicit_period=False):
    if not basis or (len(basis['segments']) < 2 and not explicit_period and not basis.get('overtime_compensation')):
        return fields
    segments = basis['segments']
    result = dict(fields)
    if 'fixed_tail_pay' in basis:
        result['_fixed_tail_pay'] = Decimal(basis['fixed_tail_pay'])
    # 年薪按原方案分段；这里只更改普通月薪的固定月基数。
    if (len(segments) > 1 or explicit_period) and all(s['monthly'] is not None and (Decimal(s['monthly']) > 0 or not Decimal(s['annual'] or 0)) for s in segments):
        amounts = {Decimal(s['monthly']) for s in segments}
        days = sum(s['workdays'] for s in segments)
        if days:
            base = q2(sum(Decimal(s['monthly'])*s['workdays'] for s in segments)/days)
        elif len(amounts) == 1:
            base = amounts.pop()
        else:
            raise PayrollBasisError('调薪月没有可用于分摊的排班工作日，请核对排班和计薪期间后再试算。')
        result.update(base_salary=base, daily_rate=daily_rate(base, fields['standard_workdays']),
                      hourly_rate=hourly_rate(base,fields['standard_workdays'],fields['daily_work_hours']))
    rates = {segment['profile_id']:hourly_rate(Decimal(segment['reference']),fields['standard_workdays'],
                                               fields['daily_work_hours']) for segment in segments}
    if len(segments) == 1 and not explicit_period:
        rates[segments[0]['profile_id']] = fields['hourly_rate']
    choices = basis.get('overtime_compensation', [])
    actual_rates = used_overtime_rates(basis)
    for kind in SCENES:
        # 先按发生日时薪和原场景倍率求和，再替换明确付费的那些日期所采用的倍率。
        default = OVERTIME_MULTIPLIERS[kind]
        total = sum((rates[segment['profile_id']] * segment[kind+'_ot'] * default
                     for segment in segments), Decimal(0))
        for entry in choices:
            if entry['scene'] == kind and entry['pay_mode'] == 'ot_pay':
                difference = entry['effective_minutes'] * (Decimal(entry['ratio']) - default)
                total += rates[entry['profile_id']] * difference
        if len(actual_rates.get(kind, set())) == 1:
            result[kind+'_ot_rate'] = next(iter(actual_rates[kind]))
        result[kind+'_ot_pay'] = q2(total / 60)
    result['total_ot_pay'] = sum(result[k+'_ot_pay'] for k in ('workday','restday','holiday'))
    return result


def explanation(detail):
    basis = detail.salary_rate_basis
    if not isinstance(basis, dict) or len(basis.get('segments', [])) < 2:
        return None
    segments = basis['segments']
    if any(s['monthly'] is None or (not Decimal(s['monthly']) and Decimal(s['annual'] or 0)) for s in segments):
        return None
    days = sum(s['workdays'] for s in segments)
    if not days:
        return None
    weighted = q2(sum(Decimal(s['monthly']) * s['workdays'] for s in segments) / days)
    public = []
    for index, segment in enumerate(segments):
        end = basis['through']
        if index + 1 < len(segments):
            end = (date.fromisoformat(segments[index+1]['start']) - timedelta(days=1)).isoformat()
        public.append({'start': segment['start'], 'end': end, 'monthly': segment['monthly'],
                       'workdays': segment['workdays']})
    return {'workdays': days, 'weighted_monthly': str(weighted), 'segments': public}


async def disputed_basis(db, employee_id, basis):
    if not basis:
        return False
    from app.services.salary_contract_basis import disputed_profile_ids
    segments = basis['segments']
    used = [s['profile_id'] for s in segments if len(segments) == 1 or s['workdays'] or
            s['workday_ot'] or s['restday_ot'] or s['holiday_ot'] or (not s['monthly'] and s['annual'])]
    return bool(await disputed_profile_ids(db, employee_id, used))


async def rate_status(db, detail, start, end):
    employee = await db.get(Employee,detail.employee_id)
    profiles = (await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id==detail.employee_id,
        SalaryProfile.status=='active',SalaryProfile.effective_from<=end))).all()
    rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==detail.employee_id,
        DailyAttendance.work_date.between(start,end)))).all()
    try:
        await check_records(db, attendance_rows(employee, rows))
        current = salary_basis(employee, profiles, rows, start, end, pay_month=detail.period if detail.attendance_period_basis is not None else None)
        rates = used_overtime_rates(current)
        if any(len(values) > 1 for values in rates.values()):
            from app.models.payroll import PayrollTask, SalaryItem
            items = (await db.scalars(select(SalaryItem).join(PayrollTask, PayrollTask.scheme_id == SalaryItem.scheme_id)
                           .where(PayrollTask.id == detail.task_id))).all()
            check_formula_rates(employee, rates, items)
    except (PayrollBasisError, ValueError) as error:
        return str(error)
    if await disputed_basis(db, detail.employee_id, current):
        return '本期采用的月薪与已核对的合同金额不一致，请先核对合同和薪资档案。'
    if detail.salary_rate_basis is None and (not current or len(current['segments']) < 2):
        if current and current.get('overtime_compensation'):
            return '旧工资草稿未记录加班费或调休的选择，请重新试算后再锁定。'
        if current:
            from app.models.salary_adjust_effect import SalaryAdjustApprovalEffect
            adopted = await db.scalar(select(SalaryAdjustApprovalEffect.profile_id).where(
                SalaryAdjustApprovalEffect.profile_id == current['segments'][0]['profile_id']))
            if adopted:
                return '工资试算时尚未记录这次调薪依据，请重新试算后再锁定。'
        return None
    if (current or {}).get('overtime_compensation') != (detail.salary_rate_basis or {}).get('overtime_compensation'):
        return '加班费或调休的办理依据已变化，请重新试算本期工资。'
    if current and detail.salary_rate_basis is not None and 'overtime_days' not in detail.salary_rate_basis:
        # 历史试算没有逐日清单。保留原来可验证的工资标准和补偿依据。
        current = {key:value for key,value in current.items() if key != 'overtime_days'}
    if current != detail.salary_rate_basis:
        return '工资标准、排班工作日或加班时段已经变化，请重新试算本期工资。'
    return None
