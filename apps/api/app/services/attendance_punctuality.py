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


def observed(result, public=None, exemption=None):
    if public:
        return public_minutes(public['day'])
    if exemption:
        return exempt_minutes(exemption['coverage'], exemption['policy'])
    return result.actual_late_minutes, result.actual_early_leave_minutes


def display_punctuality(row, value=None):
    value = value or {}
    late = getattr(row, 'actual_late_minutes', None)
    early = getattr(row, 'actual_early_leave_minutes', None)
    flags = set((value.get('exceptions', row.exceptions) or '').split(','))
    return dict(
        actual_late_minutes=late,
        actual_early_leave_minutes=early,
        late_abnormal='late' in flags or (late is None and value.get('late_minutes', row.late_minutes) > 0),
        early_leave_abnormal=bool({'early', 'early_leave'} & flags)
        or (early is None and value.get('early_leave_minutes', row.early_leave_minutes) > 0),
    )


def presentation(row):
    from app.services.exempt_attendance_result import payload
    value = payload(row)
    return dict(attendance_result=value, **display_punctuality(row, value))
