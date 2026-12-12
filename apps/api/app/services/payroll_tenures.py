"""同一考勤期间的多段任职。计薪可重叠，实际排班和加班只归属任职当天。"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from app.core.employment_dates import employment_day
from app.models.hr import LifecycleEvent
from app.services.payroll_basis import DAILY_WORK_HOURS, STANDARD_WORKDAYS
from app.services.payroll_employment import employment_context
from app.services.payroll_insurance import PayrollBasisError, q2
from app.services.payroll_segment_proration import payment_parts, POLICY


async def terms_in_window(db, employee, start, end):
    """从实际办理的入职和离职流水取日期。尚未生效的离职安排不算离职。"""
    if not employee.hire_date or employment_day(employee.hire_date) > end:
        return []
    events = list((await db.scalars(select(LifecycleEvent).where(
        LifecycleEvent.employee_id == employee.id,
        LifecycleEvent.action.in_(['hire', 'rehire', 'resign'])
    ).order_by(LifecycleEvent.id))).all())
    terms = []
    for index, entry in enumerate(events):
        if entry.action != 'rehire':
            continue
        departure = events[index - 1] if index else None
        if not departure or departure.action != 'resign':
            if start <= entry.effective_date <= end:
                raise PayrollBasisError('没有找到返聘前的离职记录，请先核对原任期的最后工作日和最后计薪日。')
            continue
        last_pay = departure.last_pay_date or departure.effective_date
        if max(last_pay, departure.effective_date) < start:
            continue
        original = events[index - 2] if index >= 2 else None
        if (not original or original.action not in ('hire', 'rehire')
                or original.effective_date > min(departure.effective_date, last_pay)
                or entry.effective_date <= departure.effective_date):
            raise PayrollBasisError('请先核对原入职日、最后工作日和返聘日。两段任职的工作日期不能重叠，计薪日期可以重叠。')
        previous = SimpleNamespace(status='left', hire_date=original.effective_date, leave_date=departure.effective_date,
                                   last_pay_date=last_pay, id=employee.id, department_id=departure.department_before or entry.department_before)
        terms.append((previous, original, entry))
    if not terms:
        return []
    latest = terms[-1][2]
    if latest.effective_date != employment_day(employee.hire_date):
        raise PayrollBasisError('返聘日期与档案不一致，请先核对各段任职记录。')
    terms.append((employee, latest, None))
    return terms


def term_profiles(profiles, hire, following):
    return [p for p in profiles if (not following or p.created_at < following.created_at)
            and (hire.action == 'hire' or p.created_at > hire.created_at)]


def _monthly_plan(person, profiles, rows, start, end, day_count_basis, pay_month):
    from app.services.payroll_rate_segments import salary_basis
    basis = salary_basis(person, profiles, rows, start, end, day_count_basis=day_count_basis,
                         pay_month=pay_month, separate_annual=True)
    if not basis:
        raise PayrollBasisError('请核对每段任职的计薪日期和工资标准。')
    plan = basis.get('day_salary_proration')
    if not plan:
        # 末段可能只有离职后继续计薪的日期，不能据此补造出勤。
        segments = basis['segments']
        from datetime import date
        intervals = []
        for i, segment in enumerate(segments):
            first = date.fromisoformat(segment['start'])
            last = date.fromisoformat(segments[i+1]['start']) - timedelta(days=1) if i+1 < len(segments) else date.fromisoformat(basis['through'])
            intervals.append(dict(start=str(first), end=str(last), days=(last-first).days+1, monthly=segment['monthly']))
        plan = dict(policy=POLICY, mode='partial', calendar_days=(end-start).days+1, calendar_segments=intervals, days=[])
    return basis, plan


async def payroll_salary_basis(db, employee, profiles, rows, start, end, *, day_count_basis=None, pay_month=None):
    from app.services.payroll_rate_segments import salary_basis, apply_segments
    terms = await terms_in_window(db, employee, start, end)
    if not terms:
        return salary_basis(employee, profiles, rows, start, end, day_count_basis=day_count_basis, pay_month=pay_month)
    by_date = {r.work_date: r for r in rows if start <= r.work_date <= end}
    counted = set()
    segments, choices, overtime, plans, summary, dates = [], [], [], [], [], []
    # 各任期各自结算到分，再按加班类别合计。分段明细之和必须等于工资项目。
    from app.services.payroll_overtime_compensation import SCENES
    by_scene = {kind: Decimal(0) for kind in SCENES}
    standard = Decimal(day_count_basis['days']) if day_count_basis else STANDARD_WORKDAYS
    hours = Decimal((day_count_basis or {}).get('daily_work_hours', DAILY_WORK_HOURS))
    fields = dict(standard_workdays=standard, daily_work_hours=hours)
    for person, hire, following in terms:
        info = employment_context(person, start, end)
        first = max(hire.effective_date, start)
        work_end = min(end, employment_day(person.leave_date)) if person.leave_date else end
        selected = []
        day = first
        while day <= work_end:
            if day not in by_date or day in counted:
                raise PayrollBasisError(f'{day} 的任职或考勤资料不完整，请核对该日排班和日报。')
            counted.add(day)
            selected.append(by_date[day])
            day += timedelta(days=1)
        if info['pay_work_calendar_days'] < info['work_calendar_days']:
            raise PayrollBasisError('本期有工作日期晚于计薪截止日，请先核对每段的工资。')
        available = term_profiles(profiles, hire, following)
        basis, plan = _monthly_plan(person, available, selected, start, end, day_count_basis, pay_month)
        base, reduction = payment_parts(fields, plan)
        calc = apply_segments(fields, basis, explicit_period=True)
        for kind in by_scene:
            by_scene[kind] += calc[kind + '_ot_pay']
        summary.append(dict(start=str(first), end=basis['through'],
            workdays=sum(r['workdays'] for r in basis['segments']), gross_base=str(q2(base)),
            attendance_reduction=str(q2(reduction)), overtime_pay=str(calc['total_ot_pay'])))
        segments.extend(basis['segments'])
        choices.extend(basis.get('overtime_compensation', []))
        overtime.extend(basis['overtime_days'])
        plans.append(plan)
        dates.append(dict(info, entry_id=hire.id, next_entry_id=following.id if following else None))
    if any(day not in counted and (r.standard_minutes or r.actual_minutes or r.workday_ot_minutes
                                  or r.restday_ot_minutes or r.holiday_ot_minutes) for day,r in by_date.items()):
        raise PayrollBasisError('两段任职之间仍有排班工时或出勤记录，请先核对，不会自动计入返聘工资。')
    result = dict(version=2, through=summary[-1]['end'], segments=segments, overtime_days=overtime,
                  employment_terms=summary, employment_dates=dates,
                  day_salary_proration=dict(policy=POLICY, mode='multiple_terms', terms=plans,
                      days=[d for plan in plans for d in plan['days']]))
    result['employment_overtime'] = {kind: str(value) for kind, value in by_scene.items()}
    if day_count_basis:
        result['day_count_basis'] = day_count_basis
    if choices:
        result['overtime_compensation'] = choices
    return result
