"""工资采用已生效的逐日加班补偿；原考勤分钟继续用于考勤统计。"""
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import or_, select

from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent
from app.services.overtime_execution import reference, supported
from app.services.payroll_basis import OVERTIME_MULTIPLIERS
from app.services.payroll_insurance import PayrollBasisError

SCENES = ('workday', 'restday', 'holiday')
REVIEW = '日报的加班分钟、补偿方式或规则依据无法核对，请先核对并重算考勤，再重新试算工资。'


def decimal_ratio(value):
    try:
        ratio = Decimal(str(value))
        if not ratio.is_finite() or ratio <= 0:
            raise PayrollBasisError(REVIEW)
        return ratio
    except (InvalidOperation, TypeError, ValueError):
        raise PayrollBasisError(REVIEW) from None


def compensation(row):
    basis = getattr(row, 'overtime_basis', None)
    if basis is None:
        if (getattr(row, 'rule_version', None) or '').startswith('ot'):
            raise PayrollBasisError(REVIEW)
        return None
    if not isinstance(basis, dict):
        raise PayrollBasisError(REVIEW)
    if 'pay_mode' not in basis:
        # 只在核对过原规则确实付加班费后采用旧日报。
        return None
    mode = basis['pay_mode']
    kind = basis.get('scene')
    minutes = basis.get('effective_minutes')
    if mode not in ('ot_pay', 'compensatory') or kind not in SCENES or type(minutes) is not int or minutes < 0:
        raise PayrollBasisError(REVIEW)
    if minutes != getattr(row, kind+'_ot_minutes') or any(getattr(row, k+'_ot_minutes') for k in SCENES if k != kind):
        raise PayrollBasisError(REVIEW)
    result = dict(day=row.work_date.isoformat(), scene=kind, effective_minutes=minutes, pay_mode=mode,
                  ratio=str(decimal_ratio(basis.get('ratio'))), compensatory_ratio=str(decimal_ratio(basis.get('compensatory_ratio'))),
                  version_id=basis.get('version_id'), event_id=basis.get('event_id'), digest=basis.get('digest'))
    if mode == 'compensatory':
        if type(basis.get('comp_leave_type_id')) is not int:
            raise PayrollBasisError(REVIEW)
        result['comp_leave_type_id'] = basis['comp_leave_type_id']
    return result


def _verified_view(row, basis, record, verified_versions):
    from app.services.rule_versions import scope
    if not record:
        raise PayrollBasisError(REVIEW)
    event, version = record
    if event.action != 'enabled' or version.id != basis['version_id'] or version.digest != basis.get('digest'):
        raise PayrollBasisError(REVIEW)
    if version.id not in verified_versions:
        supported(version)
        verified_versions.add(version.id)
    scope_kind, employees = scope(version.snapshot)
    if scope_kind != 'employee' or row.rule_version != reference(basis) or row.employee_id not in employees:
        raise PayrollBasisError(REVIEW)
    settings = version.snapshot
    kind = basis.get('scene')
    minutes = basis.get('effective_minutes')
    if (not version.effective_from <= row.work_date <= version.effective_to
            or kind not in SCENES or kind != settings.get('rule_type')
            or type(minutes) is not int or minutes < 0 or minutes != getattr(row, kind+'_ot_minutes')
            or decimal_ratio(basis.get('ratio')) != decimal_ratio(settings.get('ratio'))):
        raise PayrollBasisError(REVIEW)
    entry = compensation(row)
    mode = settings.get('pay_mode')
    if entry is None:
        if mode != 'ot_pay' or decimal_ratio(settings.get('ratio')) != OVERTIME_MULTIPLIERS[kind]:
            raise PayrollBasisError(REVIEW)
    elif (entry['pay_mode'] != mode
          or (mode == 'compensatory' and entry['comp_leave_type_id'] != settings.get('comp_leave_type_id'))
          or Decimal(entry['compensatory_ratio']) != decimal_ratio(settings.get('compensatory_ratio'))):
        raise PayrollBasisError(REVIEW)
    return dict(state='verified', pay_mode=mode, effective_minutes=minutes, ratio=str(decimal_ratio(settings['ratio'])),
                compensatory_ratio=str(decimal_ratio(settings['compensatory_ratio'])))


async def verified_compensation_views(db, rows):
    """只核对传入的可见日报。单日资料有问题时，其他日期可以照常查看。"""
    adopted = []
    result = {}
    for row in rows:
        basis = getattr(row, 'overtime_basis', None)
        if basis is None and not (getattr(row, 'rule_version', None) or '').startswith('ot'):
            continue
        result[row.id] = {'state': 'review'}
        if isinstance(basis, dict) and type(basis.get('version_id')) is int and type(basis.get('event_id')) is int:
            adopted.append((row, basis))
    if not rows:
        return result
    ids = {basis['event_id'] for row, basis in adopted}
    events = (await db.execute(select(OvertimeExecutionEvent, AttendanceRuleVersion)
              .join(AttendanceRuleVersion, AttendanceRuleVersion.id == OvertimeExecutionEvent.version_id)
              .where(OvertimeExecutionEvent.id.in_(ids)))).all() if ids else []
    records = {event.id:(event, version) for event, version in events}
    verified_versions = set()
    for row, basis in adopted:
        try:
            result[row.id] = _verified_view(row, basis, records.get(basis['event_id']), verified_versions)
        except (PayrollBasisError, TypeError, KeyError, ValueError, ArithmeticError):
            continue
    # 核对来源当天的已转入分钟。以后员工请调休或额度到期不改变该日选择。
    from app.models.comp_credit import OvertimeLeaveCredit as Credit
    from app.services.comp_credit import credited_minutes
    dates = [row.work_date for row in rows]
    latest = (await db.scalars(select(Credit).where(Credit.employee_id.in_({row.employee_id for row in rows}),
              Credit.work_date.between(min(dates), max(dates))).distinct(Credit.employee_id, Credit.work_date)
              .order_by(Credit.employee_id, Credit.work_date, Credit.id.desc()))).all()
    credits = {(entry.employee_id, entry.work_date): entry for entry in latest}
    for row in rows:
        if result.get(row.id, {}).get('state') == 'review':
            continue
        credit = credits.get((row.employee_id, row.work_date))
        basis = row.overtime_basis
        try:
            desired = credited_minutes(basis)
        except (TypeError, ValueError, ArithmeticError):
            result[row.id] = {'state':'review'}
            continue
        if desired != (credit.credited_minutes if credit else 0) or (desired and credit.overtime_basis != basis):
            result[row.id] = {'state':'review'}
    return result


async def check_records(db, rows):
    views = await verified_compensation_views(db, rows)
    if any(view['state'] == 'review' for view in views.values()):
        raise PayrollBasisError(REVIEW)


def _locked_choice(basis, day, window=None):
    if not isinstance(basis, dict):
        return 'unknown', None
    complete = 'overtime_days' in basis
    entries = basis.get('overtime_days' if complete else 'overtime_compensation', [])
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        return 'unknown', None
    try:
        for entry in entries:
            source_day = date.fromisoformat(entry['day'])
            in_period = (window.start <= source_day <= window.end if window is not None else
                         source_day.strftime('%Y-%m') == day.strftime('%Y-%m'))
            if (not in_period or entry.get('scene') not in SCENES
                    or entry.get('pay_mode') not in ('ot_pay', 'compensatory')
                    or type(entry.get('effective_minutes')) is not int or not 0 <= entry['effective_minutes'] <= 1440):
                return 'unknown', None
        if complete:
            for scene in SCENES:
                paid = sum(entry['effective_minutes'] for entry in entries
                           if entry['scene'] == scene and entry['pay_mode'] == 'ot_pay')
                if paid != sum(segment[scene+'_ot'] for segment in basis['segments']):
                    return 'unknown', None
    except (TypeError, KeyError, ValueError):
        return 'unknown', None
    today = [entry for entry in entries if entry.get('day') == day.isoformat()]
    if today:
        modes = {entry.get('pay_mode') for entry in today}
        if (len(modes) != 1 or not modes <= {'ot_pay','compensatory'} or
                any(type(entry.get('effective_minutes')) is not int or entry['effective_minutes'] < 0 for entry in today)):
            return 'unknown', None
        minutes = sum(entry['effective_minutes'] for entry in today)
        return (modes.pop() if minutes else 'none'), minutes
    if complete:
        return 'none', 0
    segments = basis.get('segments')
    if isinstance(segments,list) and segments and all(isinstance(segment,dict)
            and all(type(segment.get(kind+'_ot')) is int and segment[kind+'_ot']==0 for kind in SCENES)
            for segment in segments):
        return 'none', 0
    return 'unknown', None


async def locked_day_compensations(db, employee_dates):
    """查询指定日期所有已锁工资采用的加班方式，调整单仍保留原工资口径。"""
    from collections import defaultdict
    from app.models.payroll import PayrollDetail, PayrollTask
    from app.services.payroll_attendance_periods import saved_window
    days = defaultdict(set)
    for employee_id, day in employee_dates:
        days[employee_id].add(day)
    if not days:
        return {}
    source_months = {day.strftime("%Y-%m") for dates in days.values() for day in dates}
    result = {}
    rows = (await db.execute(select(PayrollDetail.employee_id, PayrollDetail.period, PayrollDetail.task_id,
            PayrollDetail.salary_rate_basis, PayrollDetail.attendance_period_basis)
            .join(PayrollTask, PayrollTask.id == PayrollDetail.task_id)
            .where(PayrollTask.status == 'locked', PayrollDetail.employee_id.in_(days),
                   or_(PayrollDetail.period.in_(source_months), PayrollDetail.attendance_period_basis.is_not(None)))
            .order_by(PayrollDetail.task_id))).all()
    for employee_id, period, task_id, basis, period_basis in rows:
        window = saved_window(period, period_basis)
        for day in days[employee_id]:
            if window.start <= day <= window.end:
                mode, minutes = _locked_choice(basis, day, window)
                result.setdefault((employee_id, day), []).append(dict(task_id=task_id, pay_mode=mode,
                                                                      effective_minutes=minutes))
    return result
