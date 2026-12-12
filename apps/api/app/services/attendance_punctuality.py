"""把实际迟到、早退与是否标记异常分别提供给考勤页面。"""
from app.services.overtime_intervals import merge, subtract
from app.services.public_attendance_intervals import intersect, minutes


def public_minutes(day):
    required = day['coverage']['intervals']['normal_punch_required']
    if not required or day['punch_exempt'] or day.get('skip_punctuality'):
        return None, None
    start, end = day['normal_punch_bounds']
    late = None if start is None else day.get(
        'flex_late_minutes', minutes(intersect(required, [(required[0][0], start)])))
    early = None if end is None else minutes(intersect(required, [(end, required[-1][1])]))
    return late, early


def exempt_minutes(coverage, policy):
    intervals = coverage['intervals']
    required = subtract(intervals['work'], merge(intervals['exempt_leave'] + intervals['deducted_leave']))
    if not required or policy['punch_exempt'] or coverage.get('skip_punctuality'):
        return None, None
    start, end = coverage['punch_bounds']
    late = None if start is None else max(0, coverage.get('flex_late_minutes', start - required[0][0]))
    early = None if end is None else max(0, required[-1][1] - end)
    return late, early


def display_punctuality(row, value=None):
    late = getattr(row, 'actual_late_minutes', None)
    early = getattr(row, 'actual_early_leave_minutes', None)
    current_result = late is not None or early is not None
    if current_result and value is not None:
        if value is getattr(row, 'closing_result', None):
            source = row.closing_basis['evidence']['source']
            if source.get('elapsed_attendance') is None:
                late, early = public_minutes(source)
        elif value is getattr(row, 'public_result', None):
            late, early = public_minutes(row.public_basis['day'])
        elif value is getattr(row, 'exempt_result', None):
            basis = row.exempt_basis
            late, early = exempt_minutes(basis['coverage'], basis['parameters'])
    value = value or {}
    flags = set((value.get('exceptions', row.exceptions) or '').split(','))
    return dict(
        actual_late_minutes=late,
        actual_early_leave_minutes=early,
        late_abnormal='late' in flags or (not current_result and value.get('late_minutes', row.late_minutes) > 0),
        early_leave_abnormal=bool({'early', 'early_leave'} & flags)
        or (not current_result and value.get('early_leave_minutes', row.early_leave_minutes) > 0),
    )


def presentation(row):
    from app.services.exempt_attendance_result import payload
    value = payload(row)
    return dict(attendance_result=value, **display_punctuality(row, value))


def measured_totals(days):
    totals = {}
    for field in ('actual_late_minutes', 'actual_early_leave_minutes'):
        minutes_recorded = [day[field] for day in days if day[field] is not None]
        if minutes_recorded:
            totals[field] = sum(minutes_recorded)
    return totals


def period_punctuality(days):
    """只合计有实际记录的时长，异常天数按每天适用的宽限判断。"""
    return dict(
        **measured_totals(days),
        late_days=sum(d['late_abnormal'] for d in days),
        early_leave_days=sum(d['early_leave_abnormal'] for d in days),
    )
