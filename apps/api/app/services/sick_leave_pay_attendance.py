"""Read the approved leave and net shift evidence used by sick-leave payroll."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from app.core.attendance_timezones import AttendanceTimezoneError, local_to_utc
from app.models.attendance import AttendanceShift, ShiftSchedule
from app.services import actual_attendance_shifts, attendance_freshness, daily_timezone_leaves
from app.services.daily_time_intervals import POLICY as TIMEZONE_POLICY
from app.services.daily_time_intervals import history_records, history_token, scheduled_utc_intervals
from app.services.leave_work_minutes import LeaveInterval, leave_intervals_on_axis, union_intervals, work_intervals
from app.services.public_outing_preview import verify_leave
from app.services.rule_versions import digest
from app.services.sick_leave_pay import SickLeavePayConfigError

POLICY = 'sick-leave-pay-attendance-v1'
SICK = 'sick'
MINUTES_PER_DAY = 1440
ONE_DAY = timedelta(days=1)
LEGACY_TIMEZONE = 'Asia/Shanghai'


@dataclass(frozen=True)
class SickLeaveAttendanceDay:
    sick_day: date
    scheduled_minutes: int
    sick_minutes: int
    attendance_ref: str


@dataclass(frozen=True)
class SickLeaveAttendance:
    days: tuple[SickLeaveAttendanceDay, ...]
    basis: dict


@dataclass(frozen=True)
class _ScheduleInputs:
    assignments: dict
    daily: dict
    pending: dict
    histories: dict
    shift_for_day: Callable


def _review(day, problem):
    raise SickLeavePayConfigError(f'{day}的病假工资需要核对：{problem}。请由薪资专员与考勤管理员核对后再算薪。')


def _intersection(left, right):
    return [(max(a, x), min(b, y)) for a, b in left for x, y in right if max(a, x) < min(b, y)]


def _minutes(intervals):
    return sum(end - start for start, end in intervals)


def _interval(row, day):
    if not (0 <= row.start_minute < MINUTES_PER_DAY and 0 <= row.end_minute <= MINUTES_PER_DAY):
        _review(day, '请假的原始起止时间无效')
    try:
        return list(leave_intervals_on_axis(day, [LeaveInterval(row.start_date, row.end_date,
                                                               row.start_minute, row.end_minute)]))
    except ValueError:
        _review(day, '请假的原始起止时间无效')


def _sick_records(source, employee_id, start, end):
    rows = [r for r in source.records.get(employee_id, ()) if r.start_date <= end and r.end_date >= start]
    linked = {r.approval_instance_id: r for r in rows}
    for inst, dates in source.owned_instances.get(employee_id, ()):
        form = inst.form_snapshot
        if form.get('leave_type') != SICK or dates and (dates[0] > end or dates[1] < start):
            continue
        row = linked.get(inst.id)
        if row is None or row.leave_type != SICK or row.status not in ('approved', 'cancelled'):
            _review(start if dates is None else max(start, dates[0]), '已批准的病假申请与考勤请假记录无法对应')
    return sorted((r for r in rows if r.leave_type == SICK and r.status == 'approved'), key=lambda r: r.id)


def _leave_proof(source, row, day):
    inst, effect = source.instances.get(row.approval_instance_id), source.effects.get(row.id)
    try:
        verify_leave(row, effect, inst)
    except (ValueError, TypeError, KeyError, AttributeError):
        _review(day, '病假记录与原申请、批准状态或生效凭据无法对应')
    return {
        'leave_record_id': row.id, 'leave_status': row.status, 'approval_instance_id': inst.id,
        'approval_status': inst.status, 'source_id': effect.source_id, 'payload_hash': effect.payload_hash,
        'start_date': row.start_date.isoformat(), 'start_minute': row.start_minute,
        'end_date': row.end_date.isoformat(), 'end_minute': row.end_minute,
    }


async def _load_schedule_inputs(db, employee_id, start, end):
    # A night shift assigned on the day before this window may contribute payable minutes.
    first = start - ONE_DAY
    rows = (await db.execute(select(ShiftSchedule, AttendanceShift).outerjoin(
        AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id,
    ).where(ShiftSchedule.employee_id == employee_id, ShiftSchedule.work_date.between(first, end))
        .execution_options(populate_existing=True))).all()
    assignments = {row.work_date: (row, shift) for row, shift in rows}
    shift_for_day = await actual_attendance_shifts.for_schedule(db, {
        (employee_id, day): shift for day, (_, shift) in assignments.items() if shift is not None
    })
    snapshots, pending = await attendance_freshness.status(db, [employee_id], first, end)
    histories = await history_records(db, [employee_id], first, end)
    return _ScheduleInputs(assignments, {row.work_date: row for row in snapshots}, pending, histories, shift_for_day)


def _timezone(history):
    return history.timezone if history is not None else LEGACY_TIMEZONE


def _check_clock(day, spans, zone):
    anchor = datetime.combine(day, time())
    try:
        for start, end in spans:
            begin = local_to_utc(anchor + timedelta(minutes=start), zone)
            finish = local_to_utc(anchor + timedelta(minutes=end), zone)
            if finish <= begin:
                _review(day, '当地时间换算后无法确认排班或请假的先后顺序')
    except AttendanceTimezoneError:
        _review(day, '当地排班或请假边界遇到时钟跳时、重复或无效时区')


def _coverage_conflicts(daily, net, day):
    """Read source intervals before public attendance subtracts approved leave."""
    spans = []
    try:
        if daily.exempt_basis is not None:
            exempt = daily.exempt_basis
            spans += net if exempt['parameters']['punch_exempt'] else exempt['coverage']['intervals']['exempt_leave']
        combined = []
        if daily.public_basis is not None:
            combined.append(daily.public_basis['day'])
        if daily.closing_basis is not None:
            combined.append(daily.closing_basis['evidence']['source'])
        for source in combined:
            spans += net if source['punch_exempt'] else source['coverage']['intervals']['exempt_leave']
            for item in source['public_sources']:
                spans += item['approved_intervals']
        return union_intervals(spans)
    except (KeyError, ValueError, TypeError):
        _review(day, '日报保存的公出或豁免时段无法核对')


def _planned_day(inputs, employee_id, day):
    work, proof, uncertain = [], [], []
    current_history = inputs.histories.get((employee_id, day))
    for origin, offset in ((day - ONE_DAY, -MINUTES_PER_DAY), (day, 0)):
        entry = inputs.assignments.get(origin)
        daily = inputs.daily.get(origin)
        if entry is None:
            if origin == day or (daily is not None and daily.shift_id is not None):
                _review(day, '找不到与考勤日报对应的工作班或休息班排班')
            continue
        assignment, shift = entry
        if shift is None or shift.status != 'active':
            _review(day, '排班引用的班次缺失或已停用')
        try:
            shift_definition = inputs.shift_for_day(employee_id, origin)
            net = work_intervals(shift_definition)
        except (ValueError, TypeError, KeyError):
            _review(day, '排班净工作时段无法确认')
        spans = _intersection([(a + offset, b + offset) for a, b in net], [(0, MINUTES_PER_DAY)])
        if not spans and origin != day:
            continue
        if (daily is None or (employee_id, origin) in inputs.pending or daily.shift_id != shift.id
                or daily.standard_minutes != _minutes(net)):
            _review(day, f'{origin}的日报缺少有效排班依据，请先在考勤工作台重新计算')
        history = inputs.histories.get((employee_id, origin))
        zone = _timezone(history)
        if zone != _timezone(current_history):
            _review(day, '跨夜班进入另一个时区生效日，无法确认当地病假归属')
        planned_utc = None
        if history is not None and spans:
            try:
                planned_utc = [[a.isoformat(), b.isoformat()] for a, b in
                               scheduled_utc_intervals(origin, shift_definition, zone)]
            except AttendanceTimezoneError:
                _review(day, '原排班遇到时钟跳时、重复或无效时区')
            normal_basis = daily.normal_time_basis
            if (not isinstance(normal_basis, dict) or normal_basis.get('policy') != TIMEZONE_POLICY
                    or normal_basis.get('local_timezone') != zone
                    or normal_basis.get('group_timezone_history_id') != history.id
                    or normal_basis.get('planned_utc_intervals') != planned_utc):
                _review(day, f'{origin}的日报与当地时区排班依据无法对应，请先重新计算考勤')
        if spans and (shift.shift_kind == 'free' or not shift.punch_required):
            uncertain += spans
        elif spans:
            incompatible = _coverage_conflicts(daily, net, day)
            uncertain += _intersection(spans, [(a + offset, b + offset) for a, b in incompatible])
        work += spans
        proof.append({
            'schedule_date': origin.isoformat(), 'schedule_id': assignment.id, 'schedule_source': assignment.source,
            'shift_id': shift.id, 'shift_status': shift.status, 'shift_kind': shift.shift_kind,
            'daily_attendance_id': daily.id, 'basis_event_id': daily.basis_event_id,
            'input_signature': daily.input_signature, 'local_timezone': zone,
            'closing_digest': daily.closing_basis['digest'] if daily.closing_basis is not None else None,
            'timezone_history': history_token(history) if history is not None else None,
            'net_work_segments': [list(span) for span in spans], 'original_planned_utc': planned_utc,
        })
    merged = union_intervals(work)
    if _minutes(merged) != _minutes(work):
        _review(day, '上一排班日的跨夜班与当天排班重叠，无法唯一确定当天净排班')
    return merged, proof, uncertain, _timezone(current_history)


def _day_basis(source, sick, other, inputs, employee_id, day):
    by_leave = [(r, _intersection(_interval(r, day), [(0, MINUTES_PER_DAY)])) for r in sick
                if r.start_date <= day <= r.end_date]
    by_leave = [(row, spans) for row, spans in by_leave if spans]
    if not by_leave:
        return None
    leaves = [_leave_proof(source, row, day) for row, _ in by_leave]
    work, schedules, uncertain, zone = _planned_day(inputs, employee_id, day)
    sick_work = union_intervals(_intersection(work, [span for _, spans in by_leave for span in spans]))
    if _intersection(uncertain, sick_work):
        _review(day, '病假与免打卡、豁免或已合并处理的公出考勤重叠')
    for row in other:
        if row.start_date <= day <= row.end_date and _intersection(sick_work, _interval(row, day)):
            _review(day, '批准病假与另一种已批准请假在同一净工作段内重叠')
    _check_clock(day, work + sick_work, zone)
    return {
        'date': day.isoformat(), 'scheduled_minutes': _minutes(work), 'sick_minutes': _minutes(sick_work),
        'local_timezone': zone, 'sick_work_segments': [list(span) for span in sick_work],
        'leaves': leaves, 'schedules': schedules,
    }


async def load_sick_leave_pay_attendance(db, *, employee_id: int, start: date, end: date,
                                         source=None) -> SickLeaveAttendance:
    """Call under the existing payroll attendance source lock for both calculation and replay."""
    if end < start:
        raise SickLeavePayConfigError('工资采用的考勤日期顺序不正确，请由薪资专员核对。')
    if source is None:
        source = await daily_timezone_leaves.load(db, [employee_id], start, end)
    sick = _sick_records(source, employee_id, start, end)
    basis = {'version': POLICY, 'employee_id': employee_id, 'start': start.isoformat(), 'end': end.isoformat(), 'days': []}
    days = []
    if sick:
        inputs = await _load_schedule_inputs(db, employee_id, start, end)
        other = [r for r in source.records.get(employee_id, ()) if r.status == 'approved' and r.leave_type != SICK]
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            detail = _day_basis(source, sick, other, inputs, employee_id, day)
            if detail is None:
                continue
            ref = digest([POLICY, employee_id, detail])
            basis['days'].append(dict(detail, attendance_ref=ref))
            if detail['sick_minutes']:
                days.append(SickLeaveAttendanceDay(day, detail['scheduled_minutes'], detail['sick_minutes'], ref))
    return SickLeaveAttendance(tuple(days), dict(basis, digest=digest(basis)))
