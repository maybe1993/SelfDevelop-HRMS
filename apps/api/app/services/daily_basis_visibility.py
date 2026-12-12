"""按查看权限整理日报依据，不改动计算或锁定时保存的原始资料。"""


def _fields(value, names):
    if not isinstance(value, dict) or any(type(value.get(k)) not in (int, str) for k in names):
        return None
    return {k: value[k] for k in names}


def _public_summary(value):
    plan = _fields(value, ('execution_name', 'execution_version_id'))
    if not plan or not isinstance(value.get('day'), dict):
        return None
    minutes = _fields(value['day'].get('coverage'), ('public_minutes', 'punch_public_overlap_minutes'))
    return dict(plan, day={'coverage': minutes}) if minutes else None


def _statistic_summary(value):
    plan = _fields(value, ('execution_name', 'rule_version_id', 'day_version_id', 'event_id', 'basis'))
    if not plan:
        return None
    calculation = _fields(value.get('calculation'), ('candidate_minutes', 'after_cap_minutes',
        'after_step_minutes', 'trial_minutes', 'reduced_minutes', 'reason'))
    coverage = _fields(value.get('coverage'), ('deducted_leave_minutes',))
    return dict(plan, calculation=calculation, coverage=coverage) if calculation and coverage else None


def _normal_summary(value):
    if not isinstance(value, dict):
        return None
    if 'policy' in value:
        # 不返回实际出勤的分段，分段间的空缺也可能还原请假时段。
        return _fields(value, ('policy', 'attendance_source', 'local_timezone', 'standard_minutes', 'actual_minutes'))
    # 不定时班保存原始配对，免打卡班保存排班工作段，均未扣请假。
    spans = value.get('intervals')
    if (value.get('mode') in ('schedule', 'paired_punches') and isinstance(spans, list)
            and all(isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
                    for pair in spans)):
        return dict(mode=value['mode'], intervals=spans, unpaired=value.get('unpaired') is True)
    return None


def _day_summary(value):
    if not isinstance(value, dict):
        return None
    # 归属版本和说明供核对。请假时段的校验值只供系统判断是否需要重算。
    return {k: value[k] for k in ('policy', 'work_date', 'versions', 'basis') if k in value}


def visible_daily_basis(row, can_read_leave):
    if can_read_leave:
        return {k: getattr(row, k) for k in ('exempt_basis', 'closing_basis', 'public_basis',
            'outing_basis', 'trip_basis', 'normal_time_basis', 'punch_selection_basis', 'day_ownership_basis')}
    # 选卡依据中的应打时间可能已按请假边界调整。
    return dict(exempt_basis=None, closing_basis=None, public_basis=_public_summary(row.public_basis),
                day_ownership_basis=_day_summary(row.day_ownership_basis),
                outing_basis=_statistic_summary(row.outing_basis), trip_basis=_statistic_summary(row.trip_basis),
                normal_time_basis=_normal_summary(row.normal_time_basis),
                punch_selection_basis=None if row.leave_minutes else row.punch_selection_basis)
