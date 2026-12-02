"""同一侧的认证设备卡与审批补卡，按用途比较应打时刻。"""
from app.services.attendance_calc import PunchRow, pair_punches
from app.services.leave_work_minutes import leave_intervals_on_axis, work_intervals


def from_record(record, authenticated_device=False):
    return PunchRow(record.work_date, record.punch_type, record.punch_minute,
                    record.external_id, record.employee_id, record.source_system,
                    bool(authenticated_device), record.id)


def conflicting_sides(rows):
    return {
        side for side in ('punch_in', 'punch_out')
        if any(r.punch_type == side and r.authenticated_device for r in rows)
        and any(r.punch_type == side and r.source_system == 'makeup_approval' for r in rows)
    }


def regular_boundaries(day, shift, leaves):
    from app.services.overtime_intervals import subtract

    remaining = subtract(work_intervals(shift), leave_intervals_on_axis(day, leaves))
    return (remaining[0][0], remaining[-1][1]) if remaining else None


def select_cards(rows, boundaries, *, irregular=False):
    sides = conflicting_sides(rows)
    if not sides:
        return rows, []
    if irregular:
        from itertools import groupby
        # 不定时班可在同一天有多对卡。不同出勤段分别保留，同一连续方向内才比较重复卡。
        ordered = sorted(rows, key=lambda r: (r.punch_minute, r.punch_type == 'punch_in', r.record_id))
        selected, evidence = [], []
        for _, group in groupby(ordered, key=lambda r: r.punch_type):
            kept, explanation = select_cards(list(group), boundaries)
            selected.extend(kept)
            evidence.extend(explanation)
        return selected, evidence
    if boundaries is None:
        raise ValueError('设备卡和审批补卡存在冲突，缺少可核对的应打时刻，请联系 HR')
    chosen = list(rows)
    evidence = []
    for side, target in zip(('punch_in', 'punch_out'), boundaries):
        if side not in sides:
            continue
        candidates = [r for r in rows if r.punch_type == side]
        difference = min(abs(r.punch_minute - target) for r in candidates)
        closest = [r for r in candidates if abs(r.punch_minute - target) == difference]
        if len({r.punch_minute for r in closest}) != 1:
            label = '上班' if side == 'punch_in' else '下班'
            raise ValueError(f'{label}的两种实际时刻离应打时刻一样近，请联系 HR 核对')
        card = min(closest, key=lambda r: (not r.authenticated_device, r.source_system, r.external_id, r.record_id))
        chosen = [r for r in chosen if r.punch_type != side]
        chosen.append(card)
        evidence.append({'side': side, 'expected_minute': target, 'selected_minute': card.punch_minute,
                         'source': card.source_system, 'record_id': card.record_id})
    start, end = pair_punches(chosen)
    if start is not None and end is not None and not start < end <= start + 1440:
        raise ValueError('选出的上班和下班卡无法组成有效时段，请联系 HR 核对')
    return chosen, evidence


def shift_for_cards(day, shift, rows, leaves):
    from app.services.attendance_rules import flexible_shift
    if shift is None or not shift.flexible_minutes or not shift.punch_required:
        return shift
    boundaries = regular_boundaries(day, shift, leaves)
    if boundaries is None:
        return shift
    arrivals = [r for r in rows if r.punch_type == 'punch_in']
    if 'punch_in' in conflicting_sides(arrivals):
        arrivals, _ = select_cards(arrivals, boundaries)
    arrival, _ = pair_punches(arrivals)
    return flexible_shift(shift, arrival, boundaries[0])


def regular_selection(rows, day, shift, leaves, leave_minutes):
    """普通日报和只读核对共用选卡；保留原有全日请假处理。"""
    if shift is not None and not shift.punch_required:
        return [], None, []
    if not conflicting_sides(rows):
        return rows, None, []
    expected = regular_boundaries(day, shift, leaves)
    if expected is None and leave_minutes >= shift.work_minutes:
        return [], expected, []
    selected, evidence = select_cards(rows, expected, irregular=bool(shift and shift.irregular))
    return selected, expected, evidence


def overtime_boundaries(span, shift, day_type):
    work = work_intervals(shift) if day_type == 'work' else []
    if not work:
        return span
    return min(span[0], work[0][0]), max(span[1], work[-1][1])
