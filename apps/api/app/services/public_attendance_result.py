"""公出处理后的出勤、待补卡和异常；尚未结账不能把待补依据计为旷工。"""
import json

from app.services.attendance_punctuality import public_minutes
from app.services.exempt_attendance_result import original
from app.services.rule_versions import digest


ALGORITHM = 'public-attendance-result-v1'


def calculate(row, entry):
    if entry is None:
        return None, None
    if 'error' in entry:
        raise ValueError(entry['error'])
    day = entry['day']
    c = day['coverage']
    late_tolerance, early_tolerance = entry['tolerances']
    if any(type(n) is not int or n < 0 for n in (late_tolerance, early_tolerance)):
        raise ValueError('迟到或早退允许时间无法核对')
    alert_late, alert_early = entry.get('alert_tolerances', entry['tolerances'])
    actual_late, actual_early = public_minutes(day)
    late = max(0, (actual_late or 0) - late_tolerance)
    early = max(0, (actual_early or 0) - early_tolerance)
    raw = original(row)
    removed = {'absent', 'missing_punch', 'late', 'early', 'early_leave'}
    flags = [v for v in (raw['exceptions'] or '').split(',') if v and v not in removed]
    missing = day['normal_missing_punch'] or day['public_missing_punch']
    flags += [key for key, enabled in [('missing_punch', missing),
        ('late', (actual_late or 0) > alert_late), ('early', (actual_early or 0) > alert_early)] if enabled]
    value = dict(standard_minutes=c['scheduled_minutes'], actual_minutes=c['actual_minutes'],
                 processing_kind='public',
                 late_minutes=late, early_leave_minutes=early, is_absent=False,
                 is_missing_punch=missing, exceptions=','.join(flags) or None,
                 leave_minutes=c['deducted_leave_minutes'],
                 unproved_minutes=c['unproved_minutes'],
                 is_full_attendance=c['scheduled_minutes'] > 0 and c['actual_minutes'] == c['scheduled_minutes'],
                 rest_day=c['scheduled_minutes'] == 0)
    basis = json.loads(json.dumps(dict(entry['basis'], algorithm=ALGORITHM,
                                       raw_result=raw, day=day, result=value), ensure_ascii=False))
    basis['digest'] = digest(basis)
    return value, basis


def invalid(row):
    value=getattr(row,'public_result',None);basis=getattr(row,'public_basis',None)
    if value is None and basis is None:return False
    return (not isinstance(value,dict) or not isinstance(basis,dict)
            or basis.get('result')!=value or basis.get('raw_result')!=original(row)
            or basis.get('digest')!=digest({k:v for k,v in basis.items() if k!='digest'}))


def month_summary(rows):
    if not any(getattr(r,'public_result',None) is not None for r in rows):return None
    from app.services.exempt_attendance_result import display
    values=[display(r) for r in rows]
    return dict(processing_kind='public',actual_days=round(sum(v['actual_minutes'] for v in values)/480,1),
                actual_minutes=sum(v['actual_minutes'] for v in values),
                late_minutes=sum(v['late_minutes'] for v in values),
                early_leave_minutes=sum(v['early_leave_minutes'] for v in values),
                absent_days=sum(bool(v['is_absent']) for v in values),
                missing_punch_days=sum(bool(v['is_missing_punch']) for v in values))
