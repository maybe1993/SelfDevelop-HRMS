"""依据原工资单核对成本归属，分段不参与重新算薪或发放。"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.models.attendance import DailyAttendance
from app.models.payroll import PayrollDetailItem
from app.models.secondment import SecondmentPayrollAllocation
from app.models.system import Employee
from app.services.attendance_freshness import AttendanceInputError
from app.services.expr import ExpressionError
from app.services.payroll_basis import DAILY_WORK_HOURS, OVERTIME_MULTIPLIERS, STANDARD_WORKDAYS
from app.services.payroll_calc import collect_references
from app.services.payroll_employment import snapshot
from app.services.payroll_inputs import aggregate_attendance
from app.services.payroll_insurance import PayrollBasisError, hourly_rate, q2
from app.services.rule_versions import digest
from app.services.secondment import employee_segments, needs_review, split_payroll_employees


ZERO = Decimal(0)
FIXED_FORMULAS = {'base_salary', 'base_salary*attendance_factor', 'attendance_factor*base_salary',
    'base_salary*actual_days/standard_days','base_salary/standard_days*actual_days',
    'base_salary*(actual_days/standard_days)'}
MINUTES_FORMULAS = {formula: field for field in ('late_minutes', 'early_leave_minutes', 'leave_minutes', 'absent_minutes')
                   for formula in (f'{field}*hourly_rate/60', f'hourly_rate*{field}/60')}
OVERTIME_FORMULAS = {f'{scene}_ot_pay': (scene,) for scene in OVERTIME_MULTIPLIERS}
OVERTIME_FORMULAS['total_ot_pay'] = tuple(OVERTIME_MULTIPLIERS)
PERSONAL_REFERENCES = {'si_employee', 'hf_employee', 'si_base', 'hf_base', 'tax', 'taxable_income', 'net_pay'}


def apportion(amount, weights):
    """用原单金额作上限，按累计比例舍入，确保分钱后的和仍等于原金额。"""
    total = sum(weights, ZERO)
    if not total:
        return [ZERO] * len(weights) if not amount else None
    if amount != q2(amount) or any(weight < 0 for weight in weights):
        return None
    result, cumulative, assigned = [], ZERO, ZERO
    for weight in weights:
        cumulative += weight
        next_total = q2(amount * cumulative / total)
        result.append(next_total - assigned)
        assigned = next_total
    return result


def _saved_workdays(basis):
    if 'day_count_basis' not in basis:
        return STANDARD_WORKDAYS
    days = Decimal(basis['day_count_basis']['days'])
    if not days.is_finite() or days <= ZERO:
        raise PayrollBasisError('原工资的折算天数无法核对，请先核对原工资依据。')
    return days


def _fixed_weights(basis, ranges, daily, *, attendance_ratio=False):
    from app.services.payroll_dst_attendance import POLICY
    from app.services.payroll_segment_proration import POLICY as DAY_POLICY
    marker = basis.get('fixed_salary_attendance')
    daily_policy = basis.get('day_salary_proration')
    configured = (isinstance(marker, dict) and marker.get('policy') == POLICY
                  or isinstance(daily_policy, dict) and daily_policy.get('policy') == DAY_POLICY)
    if marker is not None and (not isinstance(marker,dict) or marker.get('policy') != POLICY):
        return None
    if daily_policy is not None and (not isinstance(daily_policy,dict) or daily_policy.get('policy') != DAY_POLICY):
        return None
    if attendance_ratio and isinstance(daily_policy,dict):
        totals = [ZERO for _ in ranges]
        partial = daily_policy.get('mode') == 'partial'
        if partial:
            day_count = _saved_workdays(basis)
            for part in daily_policy['calendar_segments']:
                start,end = date.fromisoformat(part['start']),date.fromisoformat(part['end'])
                covered = 0
                for ix,section in enumerate(ranges):
                    days = max(0,(min(end,section.end_date)-max(start,section.start_date)).days+1)
                    covered += days
                    totals[ix] += Decimal(part['monthly'])*days/daily_policy['calendar_days']
                if covered != part['days']: return None
        for part in daily_policy['days']:
            day = date.fromisoformat(part['day'])
            ix = next((i for i,section in enumerate(ranges) if section.start_date <= day <= section.end_date),None)
            if ix is None: return None
            if partial:
                totals[ix] -= Decimal(part['monthly']) * (1 - Decimal(part['actual'])) / day_count
            else:
                totals[ix] += Decimal(part['monthly'])*Decimal(part['actual'])
        return totals if all(value >= 0 for value in totals) else None
    if basis.get('fixed_tail_pay') is not None:
        return None
    def days(summary):
        if not attendance_ratio or not configured:
            return Decimal(summary.scheduled_days)
        if summary.fixed_salary is not None:
            return summary.fixed_salary.days
        return min(Decimal(1), Decimal(summary.actual_minutes)/summary.standard_minutes) if summary.standard_minutes else ZERO
    return [sum((Decimal(rate['monthly']) * days(summary) for day, summary, rate in daily
                 if section.start_date <= day <= section.end_date), ZERO) for section in ranges]


def _overtime_pay(amount, basis, ranges, scenes):
    if not isinstance(basis.get('overtime_days'), list):
        return None
    day_count = _saved_workdays(basis)
    rate_segments = [(date.fromisoformat(item['start']), item) for item in basis['segments']]
    choices = {(item['day'], item['scene']): item for item in basis.get('overtime_compensation', [])}
    totals = [ZERO for _ in ranges]
    expected = ZERO
    for scene in scenes:
        weights = [ZERO for _ in ranges]
        minutes = 0
        for row in basis['overtime_days']:
            if row['scene'] != scene or row['pay_mode'] != 'ot_pay':
                continue
            day = date.fromisoformat(row['day'])
            ix = next((i for i, segment in enumerate(ranges) if segment.start_date <= day <= segment.end_date), None)
            if ix is None:
                return None
            rate = next(segment for start, segment in reversed(rate_segments) if day >= start)
            choice = choices.get((row['day'], scene))
            ratio = Decimal(choice['ratio']) if choice else OVERTIME_MULTIPLIERS[scene]
            hours = Decimal(basis.get('day_count_basis', {}).get('daily_work_hours', DAILY_WORK_HOURS))
            hourly = hourly_rate(Decimal(rate['reference']), day_count, hours)
            weights[ix] += hourly * row['effective_minutes'] * ratio / 60
            minutes += row['effective_minutes']
        if minutes != sum(segment[scene + '_ot'] for _, segment in rate_segments):
            return None
        original_scene = q2(sum(weights, ZERO))
        expected += original_scene
        totals = [old + value for old, value in zip(totals, apportion(original_scene, weights))]
    return totals if expected == amount else None


def _automatic(item, detail, ranges, rows):
    if rows is None or not isinstance(detail.salary_rate_basis, dict):
        return None
    formula = ''.join((item.formula_used or '').split())
    basis = detail.salary_rate_basis
    try:
        if item.item_type == 'income' and formula in OVERTIME_FORMULAS:
            return _overtime_pay(item.amount, basis, ranges, OVERTIME_FORMULAS[formula])
        if item.item_type == 'deduction' and formula in MINUTES_FORMULAS:
            field = MINUTES_FORMULAS[formula]
            return apportion(item.amount, [sum(getattr(summary, field) for day, summary, _ in rows
                if segment.start_date <= day <= segment.end_date) for segment in ranges])
        if item.item_type == 'income' and formula in FIXED_FORMULAS:
            weights = _fixed_weights(basis, ranges, rows, attendance_ratio='attendance_factor' in formula
                                     or 'actual_days' in formula and 'standard_days' in formula)
            return apportion(item.amount, weights) if weights is not None else None
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, PayrollBasisError):
        # 原单或公式资料不完整时，由薪资专员核对，禁止猜分段金额。
        return None
    return None


async def _fresh_daily(db, detail, window):
    if not detail.attendance_snapshot:
        return None
    try:
        if await snapshot(db, detail.employee_id, window.start, window.end) != detail.attendance_snapshot:
            return None
        basis = detail.salary_rate_basis
        if not isinstance(basis, dict) or not isinstance(basis.get('segments'), list) or not basis['segments']:
            return None
        profiles = [(date.fromisoformat(item['start']), item) for item in basis['segments']]
        end = date.fromisoformat(basis['through'])
        rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == detail.employee_id,
            DailyAttendance.work_date.between(profiles[0][0], end)).order_by(DailyAttendance.work_date))).all()
        return [(row.work_date, aggregate_attendance([row]), next(item for start, item in reversed(profiles)
                 if row.work_date >= start)) for row in rows]
    except (AttendanceInputError, PayrollBasisError, ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        return None


@dataclass(frozen=True)
class Review:
    token: str
    source_current: bool
    ranges: list
    lines: list
    assigned: dict
    pending: list
    private: list
    editable_codes: set
    saved: SecondmentPayrollAllocation | None


def manual_parts(values, amount, size):
    try:
        if len(values) != size:
            return None
        parts = [Decimal(value) for value in values]
        if any(not part.is_finite() or part != part.quantize(Decimal('.0001')) for part in parts):
            return None
        if sum(parts, ZERO) != amount or any(part * amount < 0 or abs(part) > abs(amount) for part in parts):
            return None
    except (ArithmeticError, TypeError, ValueError):
        return None
    return parts


def _personal_codes(lines):
    private = {item.item_code for item in lines if item.item_type in ('tax', 'statistical')}
    dependencies = {}
    for item in lines:
        try:
            dependencies[item.item_code] = collect_references(item.formula_used or '0')
        except (ValueError, TypeError, ExpressionError):
            private.add(item.item_code)
    while True:
        restricted = {code for code, refs in dependencies.items() if refs.intersection(PERSONAL_REFERENCES | private)}
        if restricted <= private:
            return private
        private.update(restricted)


async def review(db, detail, window, ranges):
    lines = list(await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id)
                                 .order_by(PayrollDetailItem.item_code, PayrollDetailItem.id)))
    if len({item.item_code for item in lines}) != len(lines):
        raise needs_review('原工资单的薪资项编号需要核对。')
    token = digest({'detail_id': detail.id, 'segments': [part.as_dict() for part in ranges],
                    'attendance': detail.attendance_snapshot, 'rates': detail.salary_rate_basis,
                    'lines': [(item.item_code, item.item_type, item.formula_used, str(item.amount)) for item in lines]})
    record = await db.scalar(select(SecondmentPayrollAllocation).where(
        SecondmentPayrollAllocation.payroll_detail_id == detail.id))
    current = record if record is not None and record.basis_digest == token else None
    overrides = current.allocations if current is not None else {}
    rows = await _fresh_daily(db, detail, window)
    assigned, pending, private, editable = {}, [], [], set()
    restricted = _personal_codes(lines)
    for item in lines:
        code = item.item_code
        if code in restricted:
            private.append(item)
            continue
        pieces = _automatic(item, detail, ranges, rows)
        if pieces is None and rows is not None:
            editable.add(code)
            if code in overrides:
                pieces = manual_parts(overrides[code], item.amount, len(ranges))
        if pieces is None:
            pending.append(item)
        else:
            assigned[code] = pieces
    return Review(token, rows is not None, ranges, lines, assigned, pending, private, editable, record)


def line_summary(item, amount):
    return {'item_code': item.item_code, 'item_name': item.item_name,
            'item_type': item.item_type, 'amount': format(amount, '.4f')}


def segment_view(value, department_id=None):
    parts = []
    for index, segment in enumerate(value.ranges):
        if department_id is not None and segment.department_id != department_id:
            continue
        parts.append({**segment.as_dict(), 'items': [line_summary(item, value.assigned[item.item_code][index])
                      for item in value.lines if item.item_code in value.assigned]})
    return parts


async def require_reconciled_payroll(db, details, windows):
    borrowed = await split_payroll_employees(db, windows)
    for detail in details:
        if detail.employee_id not in borrowed:
            continue
        employee = await db.get(Employee, detail.employee_id)
        window = windows[detail.employee_id]
        ranges = await employee_segments(db, employee, window.start, window.end)
        if not ranges:
            continue
        value = await review(db, detail, window, ranges)
        missing = '、'.join(item.item_name for item in value.pending if item.amount != ZERO)
        if missing:
            raise needs_review(f'请由薪资专员先核对{employee.name}的借调工资分段。待分配项目为{missing}。')
