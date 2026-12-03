"""用同一份在职、考勤和补偿依据确认周期，避免重复接续。"""
from datetime import timedelta
from decimal import Decimal, ROUND_FLOOR

from sqlalchemy import select

from app.api.auth import ApiError
from app.models.attendance import LeaveQuota
from app.models.comprehensive_hours import ComprehensiveHoursSettlement as Settlement
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from app.models.system import User
from app.services.comprehensive_hours import month_start, period_window, preview
from app.services.employment_cutoffs import shanghai_today
from app.services.rule_versions import digest


def conflict(message):
    return ApiError('COMPREHENSIVE_HOURS_REVIEW_REQUIRED', message, 409)


async def existing(db, rule_id, employee_id, month):
    day = month_start(month)
    return await db.scalar(select(Settlement).where(Settlement.rule_id == rule_id,
        Settlement.employee_id == employee_id, Settlement.start_date <= day, Settlement.end_date >= day))


async def out(db, row):
    if row is None:
        return None
    actor = await db.get(User, row.actor_id)
    previous = await db.get(Settlement, row.carry_source_id) if row.carry_source_id else None
    return dict(id=row.id, rule_id=row.rule_id, employee_id=row.employee_id,
        start_date=row.start_date, end_date=row.end_date, action=row.action, reason=row.reason,
        actor_id=row.actor_id, actor_name=(actor.display_name or actor.username) if actor else None,
        confirmed_at=row.confirmed_at, source_digest=row.source_digest,
        prior_confirmation_id=row.carry_source_id, carry_in_start_date=previous.start_date if previous else None,
        carry_in_end_date=previous.end_date if previous else None, carry_in_minutes=row.carry_in_minutes,
        carry_out_minutes=row.carry_out_minutes, settlement_balance_minutes=row.settlement_balance_minutes,
        salary_minutes=row.salary_minutes, salary_month=row.salary_month, salary_included=row.salary_detail_id is not None,
        comp_credit_minutes=row.comp_credit_minutes, comp_debit_minutes=float(row.comp_debit_minutes),
        standard_minutes=row.sources['standard_minutes'], actual_minutes=row.sources['actual_minutes'],
        difference_minutes=row.sources['difference_minutes'], paid_overtime_minutes=row.sources['paid_overtime_minutes'],
        comp_overtime_minutes=row.sources['comp_overtime_minutes'],
        remaining_excess_minutes=row.sources['remaining_excess_minutes'])


async def period_preview(db, rule, employee, month, *, internal=False):
    result = await preview(db, rule, employee, month, internal=internal)
    result.update(carry_in_minutes=None, settlement_balance_minutes=None, available_actions=[],
                  default_salary_month=None, salary_month_locked=False, expected_salary_minutes=None,
                  expected_comp_credit_minutes=None, expected_comp_debit_minutes=None,
                  expected_carry_out_minutes=None, allocation_issues=[])
    if result['status'] != 'ready':
        return result
    start = result['start_date']
    previous = await db.scalar(select(Settlement).where(Settlement.employee_id == employee.id,
        Settlement.end_date < start).order_by(Settlement.end_date.desc()).limit(1))
    incoming = previous.carry_out_minutes if previous else 0
    if incoming and previous.end_date != start - timedelta(days=1):
        result['status'] = 'needs_review'
        result['issues'].append('有尚未接续的上期工时，请按先后顺序确认缺少的期间。')
        result.pop('source_digest', None)
        return result
    source_id = previous.id if incoming else None
    result['carry_in_minutes'] = incoming
    result['prior_confirmation_id'] = source_id
    net = min(result['difference_minutes'], 0) + result['remaining_excess_minutes']
    balance = net + incoming
    result['settlement_balance_minutes'] = balance
    today = shanghai_today()
    plan = {}
    if balance > 0 and result['unassigned_overtime_minutes'] > 0:
        result['allocation_issues'].append('还有日报加班未核对补偿去向。请由薪资专员先确认普通工资或调休来源，再办理该期间。')
    elif result['end_date'] < today:
        result['available_actions'] = ['carry']
        try:
            plan = await _allocation(db, rule, employee.id, 'settle', balance, result['end_date'],
                                     None, today, apply=False)
            result.update(default_salary_month=plan.get('salary_month'), salary_month_locked=plan.get('salary_month_locked', False),
                expected_salary_minutes=plan['salary_minutes'], expected_comp_credit_minutes=plan['comp_credit_minutes'],
                expected_comp_debit_minutes=plan['comp_debit_minutes'], expected_carry_out_minutes=plan['carry_out_minutes'])
            result['available_actions'].append('settle')
        except ApiError as exc:
            result['allocation_issues'].append(exc.message)
    result['source_digest'] = digest([result['source_digest'], source_id, incoming, result['default_salary_month'],
        result['salary_month_locked'], result['expected_comp_debit_minutes'], result['expected_carry_out_minutes'],
        plan.get('comp_type'), str(plan.get('comp_expires_on')), today.isoformat() if plan.get('comp_type') else None])
    return result


async def _comp_debit(db, employee_id, minutes, mode, day, *, apply):
    from app.services.comp_credit import active_type
    from app.services.comp_leave_usage import allocate, overdraft_minutes, usable_at
    from app.services.leave_usage import LeaveUsageError

    try:
        kind = await active_type(db)
        if kind is None:
            raise LeaveUsageError('请先启用唯一的调休假别，再办理工时抵扣。')
        allow_overdraft = mode == 'comp_offset_overdraft'
        usable = await usable_at(db, employee_id, kind, day)
        allowance = overdraft_minutes(kind) if allow_overdraft else 0
        available = max(0, int((usable + allowance).to_integral_value(rounding=ROUND_FLOOR)))
        quantity = min(minutes, available)
        if quantity == 0 or not apply:
            return dict(comp_debit_minutes=quantity, comp_type=kind.key)
        quotas = (await db.scalars(select(LeaveQuota).where(
            LeaveQuota.employee_id == employee_id, LeaveQuota.leave_type == kind.key)
            .order_by(LeaveQuota.year).with_for_update())).all()
        quotas = {row.year: row for row in quotas}
        sources, managed = await allocate(db, employee_id, kind, {day: quantity}, quotas,
                                          allow_overdraft=allow_overdraft)
        for year, used in managed.items():
            quotas[int(year)].used_days += Decimal(used)
    except (LeaveUsageError, ValueError) as exc:
        raise conflict(str(exc)) from None
    return dict(comp_type=kind.key, comp_debit_minutes=quantity,
                comp_allocations=dict(comp_sources=sources, managed=managed))


async def _comp_credit(db, employee_id, minutes, day, *, apply):
    from app.services.comp_credit import active_type, credit_total_minutes, ledger_days, quota_for_year
    from app.services.comp_expiry_policy import expiry_date
    from app.services.leave_reconciliation import require_review
    from app.services.leave_usage import LeaveUsageError

    try:
        kind = await active_type(db)
        if kind is None:
            raise LeaveUsageError('请先启用唯一的调休假别，再转入综合工时。')
        expires = expiry_date(kind, day)
        if not apply:
            return dict(comp_credit_minutes=minutes, comp_type=kind.key, comp_expires_on=expires)
        quota = await quota_for_year(db, employee_id, kind, day.year)
        await require_review(db, quota)
        prior = (await credit_total_minutes(db, [quota.id]))[quota.id]
        quota.granted_days += ledger_days(prior + minutes) - ledger_days(prior)
    except (LeaveUsageError, ValueError, ArithmeticError) as exc:
        raise conflict(str(exc)) from None
    return dict(comp_type=kind.key, comp_quota_id=quota.id, comp_credit_minutes=minutes, comp_expires_on=expires)


def _split_limit(hours):
    if hours is None or not hours.is_finite() or not 0 <= hours <= 2000:
        raise conflict('请先核对综合工时方案的工资或调休拆分上限。')
    return int(hours * 60)


async def _salary_target(db, employee_id, end, requested, *, apply):
    assigned = (await db.scalars(select(PayrollAttendancePeriod).where(
        PayrollAttendancePeriod.employee_id == employee_id, PayrollAttendancePeriod.active,
        PayrollAttendancePeriod.start_date <= end, PayrollAttendancePeriod.end_date >= end).limit(2))).all()
    if len(assigned) > 1:
        raise conflict('有多个工资月份对应本期考勤，请先核对员工的考勤与工资月份设置。')
    default = assigned[0].pay_month if assigned else end.strftime('%Y-%m')
    target = requested or default
    try:
        first = month_start(target)
    except ValueError as exc:
        raise conflict(str(exc)) from None
    if requested and requested != default and first < month_start(default):
        raise conflict('另选的工资月份不能早于原配置对应的工资月。')
    locked = await db.scalar(select(PayrollDetail.id)
        .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id).where(
            PayrollDetail.employee_id == employee_id, PayrollTask.period == target,
            PayrollTask.status == 'locked').limit(1))
    if locked is not None and apply:
        raise conflict('这个月的工资已锁定。请选择之后尚未锁定的工资月份，再确认结清。')
    return target, locked is not None


async def _allocation(db, rule, employee_id, action, net, end, salary_month, today, *, apply):
    values = dict(carry_out_minutes=0, salary_minutes=0, comp_credit_minutes=0, comp_debit_minutes=0)
    if action == 'carry':
        values['carry_out_minutes'] = net
    elif net < 0:
        if rule.under_hours_mode == 'defer':
            values['carry_out_minutes'] = net
        elif rule.under_hours_mode in ('comp_offset', 'comp_offset_overdraft'):
            values.update(await _comp_debit(db, employee_id, -net, rule.under_hours_mode, today, apply=apply))
            values['carry_out_minutes'] = net + values['comp_debit_minutes']
        elif rule.under_hours_mode != 'ignore':
            raise conflict('综合工时方案的欠工时处理方式无法核对。')
    elif net > 0:
        mode = rule.overtime_out_mode
        if mode not in ('to_salary', 'to_comp', 'split'):
            raise conflict('综合工时方案的超出工时处理方式无法核对。')
        salary = min(net, _split_limit(rule.split_salary_hours)) if mode == 'split' else net if mode == 'to_salary' else 0
        leave = min(net - salary, _split_limit(rule.split_comp_hours)) if mode == 'split' else net if mode == 'to_comp' else 0
        if salary:
            target, is_locked = await _salary_target(db, employee_id, end, salary_month, apply=apply)
            values.update(salary_minutes=salary, salary_month=target)
            if not apply:
                values['salary_month_locked'] = is_locked
        if leave:
            values.update(await _comp_credit(db, employee_id, leave, today, apply=apply))
        values['carry_out_minutes'] = net - salary - leave
    if salary_month and values.get('salary_month') is None:
        raise conflict('本次没有要计入工资的工时，请清除所选工资月份后再确认。')
    return values


async def confirm(db, rule, employee, payload, actor_id, *, allow_salary_override):
    reason = payload.reason.strip()
    if not reason:
        raise conflict('请填写本次确认的原因。')
    saved = await existing(db, rule.id, employee.id, payload.month)
    if saved:
        if (saved.action != payload.action or saved.source_digest != payload.source_digest
                or saved.reason != reason or payload.salary_month and payload.salary_month != saved.salary_month):
            raise conflict('该期间已有确认记录，请查看原决定。')
        return saved

    try:
        start, end = period_window(payload.month, rule.effective_month, rule.cycle_months)
    except ValueError as exc:
        raise conflict(str(exc)) from None
    today = shanghai_today()
    if end >= today:
        raise conflict('此核算周期尚未结束，可以预览，请期末再确认。')
    incompatible = await db.scalar(select(Settlement.id).where(
        Settlement.employee_id == employee.id, Settlement.end_date >= start).limit(1))
    if incompatible is not None:
        raise conflict('该员工已有覆盖该期间或之后的确认记录，请按原期间查看。')
    checked = await period_preview(db, rule, employee, payload.month, internal=True)
    if checked['status'] != 'ready' or checked.get('source_digest') != payload.source_digest:
        raise conflict('可处理工时或前期来源已变化，请刷新预览并核对后再确认。')
    if payload.action not in checked['available_actions']:
        raise conflict(checked['allocation_issues'][0] if checked['allocation_issues'] else '该期间暂不能确认所选操作。')
    if payload.salary_month and payload.salary_month != checked['default_salary_month'] and not allow_salary_override:
        raise conflict('当前账号不能改选工资月份，请联系薪资专员。')
    allocations = await _allocation(db, rule, employee.id, payload.action,
        checked['settlement_balance_minutes'], end, payload.salary_month, today, apply=True)
    sources = {key: checked[key] for key in ('standard_minutes', 'actual_minutes', 'difference_minutes',
        'paid_overtime_minutes', 'comp_overtime_minutes', 'remaining_excess_minutes', 'settlement_balance_minutes')}
    sources.update(days=checked['_sources'], comp_date=today.isoformat(), settle_mode=rule.settle_mode,
                   under_hours_mode=rule.under_hours_mode, overtime_out_mode=rule.overtime_out_mode)
    record = Settlement(rule_id=rule.id, employee_id=employee.id, start_date=start, end_date=end,
        actor_id=actor_id, reason=reason, action=payload.action, source_digest=payload.source_digest,
        sources=sources, carry_source_id=checked['prior_confirmation_id'], carry_in_minutes=checked['carry_in_minutes'],
        settlement_balance_minutes=checked['settlement_balance_minutes'], **allocations)
    db.add(record)
    await db.flush()
    return record
