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
from app.services.payroll_segment_proration import POLICY as DAY_SALARY_POLICY, AMOUNT, REVIEW, GROSS, DEDUCTION, FORMULA_ROUNDING, daily_part, payment_parts
from app.services.payroll_basis import OVERTIME_MULTIPLIERS, STANDARD_WORKDAYS
from app.services.payroll_day_count import resolve_day_count
from app.services.payroll_overtime_compensation import SCENES, check_records, compensation, decimal_ratio
from app.services.payroll_insurance import PayrollBasisError, daily_rate, hourly_rate, q2


def reference_rate(profile):
    """年薪集中发放独立于加班费；比例月发采用已设定的比例。"""
    if profile.monthly_salary is not None and (profile.monthly_salary > 0 or not profile.annual_salary):
        return Decimal(profile.monthly_salary)
    rate = Decimal(profile.annual_salary or 0) / 12
    if profile.annual_payout_mode == 'bimonthly' and profile.monthly_payout_ratio is not None:
        rate *= profile.monthly_payout_ratio
    return rate


def salary_basis(employee, profiles, rows, start, end, *, pay_month=None, day_count_basis=None, separate_annual=False):
    window_start, window_end = start, end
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
        if separate_annual and not profile.monthly_salary and profile.annual_salary is not None:
            # 集中款另计，常规月发部分按各段在职日期折算。加班仍用原档案的日常基数。
            segment = periods[-1]
            segment['monthly'] = '0' if profile.annual_payout_mode == 'quarterly' else segment['reference']
            segment['separate_annual'] = True
    actual_rows = sorted((r for r in attendance_rows(employee,rows) if start <= r.work_date <= end),
                         key=lambda r:r.work_date)
    position = 0
    choices = []
    daily_compensations = []
    fixed_days = []
    proration_days = []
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
        part = daily_part(day,segment['monthly'],daily)
        if part is not None:
            proration_days.append(part)
        if daily.fixed_salary is not None:
            fixed_days.append(dict(day=day, minutes=str(daily.fixed_salary.minutes), days=str(daily.fixed_salary.days)))
        segment['workdays'] += daily.scheduled_days
        for kind in ('workday', 'restday', 'holiday'):
            segment[kind+'_ot'] += getattr(daily,kind+'_ot_minutes')
    result = {'version': 1, 'through': end.isoformat(), 'segments': periods,
              'overtime_days': daily_compensations}
    if day_count_basis:
        result['day_count_basis'] = day_count_basis
    if fixed_days:
        result['fixed_salary_attendance'] = dict(policy=FIXED_ATTENDANCE_POLICY, days=fixed_days)
    if proration_days and all(s['monthly'] is not None and (s.get('separate_annual') or Decimal(s['monthly']) > 0 or not Decimal(s['annual'] or 0)) for s in periods):
        calendar_segments = []
        for ix, segment in enumerate(periods):
            first = date.fromisoformat(segment['start'])
            last = min(end,date.fromisoformat(periods[ix+1]['start'])-timedelta(days=1)) if ix+1<len(periods) else end
            calendar_segments.append(dict(start=str(first),end=str(last),monthly=segment['monthly'],days=max(0,(last-first).days+1)))
        result['day_salary_proration'] = dict(policy=DAY_SALARY_POLICY,days=proration_days,
            mode='tail' if fixed_tail else 'partial' if (start>window_start or end<window_end
                or employee.leave_date and employment_day(employee.leave_date)<window_end) else 'whole',
            calendar_days=(window_end-window_start).days+1,calendar_segments=calendar_segments)
        plan = result['day_salary_proration']
        if plan['mode'] == 'whole' and len({Decimal(segment['monthly']) for segment in periods}) == 1:
            plan['preserve_formula_rounding'] = True
    if fixed_tail and all(s['monthly'] is not None and (Decimal(s['monthly']) > 0 or
                          not Decimal(s['annual'] or 0)) for s in periods):
        total = sum(Decimal(s['monthly']) * s['workdays'] for s in periods)
        result['fixed_tail_pay'] = str(q2(total / STANDARD_WORKDAYS))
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


def apply_segments(fields, basis, *, explicit_period=False, attendance_restoration='actual'):
    if not basis or (len(basis['segments']) < 2 and not explicit_period and not basis.get('overtime_compensation') and not basis.get('day_salary_proration')):
        return fields
    segments = basis['segments']
    result = dict(fields)
    if 'fixed_tail_pay' in basis:
        result['_fixed_tail_pay'] = Decimal(basis['fixed_tail_pay'])
    # 年薪按原方案分段；这里只更改普通月薪的固定月基数。
    if (len(segments) > 1 or explicit_period) and all(s['monthly'] is not None and (s.get('separate_annual') or Decimal(s['monthly']) > 0 or not Decimal(s['annual'] or 0)) for s in segments):
        amounts = {Decimal(s['monthly']) for s in segments}
        days = sum(s['workdays'] for s in segments)
        if basis.get('employment_terms'):
            base = sum(Decimal(term['gross_base']) for term in basis['employment_terms'])
        elif days:
            base = q2(sum(Decimal(s['monthly'])*s['workdays'] for s in segments)/days)
        elif len(amounts) == 1:
            base = amounts.pop()
        else:
            raise PayrollBasisError('调薪月没有可用于分摊的排班工作日，请核对排班和计薪期间后再试算。')
        result['base_salary'] = base
        if not any(s.get('separate_annual') for s in segments):
            result.update(daily_rate=daily_rate(base, fields['standard_workdays']),
                          hourly_rate=hourly_rate(base,fields['standard_workdays'],fields['daily_work_hours']))
    prorated = basis.get('day_salary_proration')
    if prorated:
        parts = payment_parts(result,prorated,restoration=attendance_restoration)
        if parts is not None:
            result[GROSS],result[DEDUCTION] = parts
            result[AMOUNT] = parts[0]-parts[1]
            if prorated.get('preserve_formula_rounding'):
                result[FORMULA_ROUNDING] = Decimal(1)
            result[REVIEW] = Decimal(int((len({Decimal(row['monthly']) for row in prorated['days']}) > 1
                or prorated.get('mode') == 'partial')
                and any(Decimal(row['actual']) < 1 for row in prorated['days'])))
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
        result[kind+'_ot_pay'] = (Decimal(basis['employment_overtime'][kind])
                                  if 'employment_overtime' in basis else q2(total / 60))
    result['total_ot_pay'] = sum(result[k+'_ot_pay'] for k in ('workday','restday','holiday'))
    return result


def explanation(detail):
    basis = detail.salary_rate_basis
    if not isinstance(basis, dict):
        return None
    day_count = basis.get('day_count_basis')
    extra = {}
    if isinstance(day_count, dict):
        extra['day_count'] = {key: day_count[key] for key in ('mode', 'days', 'start_date', 'end_date')}
        if 'daily_work_hours' in day_count:
            extra['day_count']['daily_work_hours'] = day_count['daily_work_hours']
        if 'fixed_tail_pay' in basis:
            extra['fixed_tail_day_count'] = str(STANDARD_WORKDAYS)
    plan = basis.get('day_salary_proration') if isinstance(basis,dict) else None
    notice = isinstance(plan,dict) and plan.get('policy') == DAY_SALARY_POLICY
    if notice:
        extra['attendance_proration'] = 'by_effective_date'
    if basis.get('employment_terms'):
        return {**extra, 'segments': [], 'employment_terms': basis['employment_terms']}
    if len(basis.get('segments', [])) < 2:
        return {**extra, 'segments': []} if extra else None
    segments = basis['segments']
    if any(s['monthly'] is None or (not Decimal(s['monthly']) and Decimal(s['annual'] or 0)) for s in segments):
        return {**extra, 'segments': []} if day_count else None
    days = sum(s['workdays'] for s in segments)
    if not days:
        return {**extra, 'segments': []} if day_count else None
    weighted = q2(sum(Decimal(s['monthly']) * s['workdays'] for s in segments) / days)
    public = []
    for index, segment in enumerate(segments):
        end = basis['through']
        if index + 1 < len(segments):
            end = (date.fromisoformat(segments[index+1]['start']) - timedelta(days=1)).isoformat()
        public.append({'start': segment['start'], 'end': end, 'monthly': segment['monthly'],
                       'workdays': segment['workdays']})
    return {**extra, 'workdays': days, 'weighted_monthly': str(weighted), 'segments': public}


def management_explanation(detail, *, include_overtime):
    """在薪资管理明细中回看工资留存的倍率与办理方式。"""
    result = explanation(detail)
    basis = detail.salary_rate_basis
    if not include_overtime and isinstance(basis, dict) and basis.get('employment_terms'):
        return None
    if not include_overtime or not isinstance(basis, dict):
        return result
    choices = basis.get('overtime_compensation')
    if not isinstance(choices, list):
        return result

    overtime = []
    for entry in choices:
        if not isinstance(entry, dict):
            continue
        scene, mode = entry.get('scene'), entry.get('pay_mode')
        minutes = entry.get('effective_minutes')
        if (scene not in SCENES or mode not in ('ot_pay', 'compensatory')
                or type(minutes) is not int or minutes < 0):
            continue
        try:
            day = date.fromisoformat(entry['day']).isoformat()
            key = 'ratio' if mode == 'ot_pay' else 'compensatory_ratio'
            ratio = decimal_ratio(entry.get(key))
        except (KeyError, TypeError, ValueError, PayrollBasisError):
            continue
        overtime.append(dict(day=day, scene=scene, effective_minutes=minutes, pay_mode=mode, ratio=str(ratio)))

    if not overtime:
        return result
    return {**(result or {'segments': []}), 'overtime_compensation': overtime}


async def disputed_basis(db, employee_id, basis):
    if not basis:
        return False
    from app.services.salary_contract_basis import disputed_profile_ids
    segments = basis['segments']
    used = [s['profile_id'] for s in segments if basis.get('employment_terms') or len(segments) == 1 or s['workdays'] or
            s['workday_ot'] or s['restday_ot'] or s['holiday_ot'] or (not s['monthly'] and s['annual'])]
    return bool(await disputed_profile_ids(db, employee_id, used))


async def rate_status(db, detail, start, end, *, scheme=None, calendar_cache=None):
    if getattr(detail,'status',None) in ('locked','adjusted'):
        return None
    employee = await db.get(Employee,detail.employee_id)
    profiles = (await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id==detail.employee_id,
        SalaryProfile.status=='active',SalaryProfile.effective_from<=end))).all()
    rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==detail.employee_id,
        DailyAttendance.work_date.between(start,end)))).all()
    saved = detail.salary_rate_basis if isinstance(detail.salary_rate_basis, dict) else {}
    try:
        from app.services.payroll_employment import pay_period_rows
        rows = await pay_period_rows(db, employee, rows, start, end)
        await check_records(db, rows)
        day_count_basis = await resolve_day_count(
            db, scheme=scheme, employee=employee, start=start, end=end, calendar_cache=calendar_cache,
        )
        # 旧的固定方式草稿没有单独记录折算天数，复核时沿用原来的记录格式。
        if (day_count_basis['mode'] == 'fixed_21_75' and 'day_count_basis' not in saved
                and 'daily_work_hours' not in day_count_basis):
            day_count_basis = None
        from app.services.payroll_tenures import payroll_salary_basis
        current = await payroll_salary_basis(db, employee, profiles, rows, start, end,
                               pay_month=detail.period if detail.attendance_period_basis is not None else None,
                               day_count_basis=day_count_basis)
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
    if saved.get('day_count_basis') != (current or {}).get('day_count_basis'):
        if ((saved.get('day_count_basis') or {}).get('daily_work_hours')
                != ((current or {}).get('day_count_basis') or {}).get('daily_work_hours')):
            return '工资方案的每日标准工时已变化，请重新试算后再锁定。'
        return '本期工资的折算天数或原依据已变化，请重新试算后再锁定。'
    current_plan = (current or {}).get('day_salary_proration')
    saved_plan = saved.get('day_salary_proration')
    rounding_changed = (bool(current_plan and current_plan.get('preserve_formula_rounding'))
                        and isinstance(saved_plan, dict) and 'preserve_formula_rounding' not in saved_plan)
    if current_plan and (not saved_plan or rounding_changed):
        from app.models.payroll import PayrollTask, SalaryItem
        from app.services.payroll_segment_proration import uses_proportional_income
        from app.services.expr import ExpressionError
        items = (await db.scalars(select(SalaryItem).join(PayrollTask,PayrollTask.scheme_id == SalaryItem.scheme_id)
                                 .where(PayrollTask.id == detail.task_id))).all()
        try:
            adopted = uses_proportional_income(items)
        except (ExpressionError,ValueError,TypeError):
            return '本期工资公式无法核对，请由薪资专员检查后重新试算。'
        if adopted:
            if rounding_changed:
                return '本期固定工资的取整依据已更新，请先重新试算，再锁定；原草稿保留。'
            return '本期固定工资已改为按缺勤当天的工资标准折算，请先重新试算，再锁定；原草稿保留。'
        if rounding_changed:
            current = {**current, 'day_salary_proration': {
                key: value for key, value in current_plan.items() if key != 'preserve_formula_rounding'
            }}
        else:
            current = {key: value for key, value in current.items() if key != 'day_salary_proration'}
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
