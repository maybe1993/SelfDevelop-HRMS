"""海外加班使用已核对的 UTC 卡和排班，普通出勤独立计算。"""
from datetime import datetime, time, timedelta

from app.core.attendance_timezones import local_to_utc
from app.services.daily_time_intervals import context_for_day, intersect, merge, scheduled_utc_intervals, subtract
from app.services.irregular_attendance import actual_pairs
from app.services import overtime_duration


POLICY = 'attendance-ot-punch-utc-v1'
APPROVAL_POLICY = 'attendance-ot-approval-utc-v1'


def _elapsed(intervals):
    return sum((end - start for start, end in intervals), timedelta())


def _serialize(intervals):
    return [[start.isoformat(), end.isoformat()] for start, end in intervals]


def _actual_intervals(rows, shift, context):
    if any(row.record_id not in context.records or row.punch_type not in ('punch_in', 'punch_out') for row in rows):
        raise ValueError('加班打卡缺少可核对的实际时刻。')
    by_side = {}
    for row in rows:
        by_side.setdefault(row.punch_type, set()).add(context.records[row.record_id][0])
    if shift.irregular:
        actual, incomplete = actual_pairs(rows, context)
    else:
        if any(len(values) > 1 for values in by_side.values()):
            raise ValueError('加班同一侧存在多个实际打卡时刻，请先核对原卡。')
        incomplete = bool(by_side) and len(by_side) != 2
        actual = []
        if len(by_side) == 2:
            start, = by_side['punch_in']
            end, = by_side['punch_out']
            actual = [(start, end)]
    if any(end - start > timedelta(days=1) for start, end in actual):
        raise ValueError('一对加班打卡的实际间隔超过24小时，请核对打卡归属。')
    return merge(actual), incomplete


def _local_intervals(day, timezone, spans):
    anchor = datetime.combine(day, time())
    return merge((local_to_utc(anchor + timedelta(minutes=start), timezone),
                  local_to_utc(anchor + timedelta(minutes=end), timezone)) for start, end in spans)


def _punch_proof(rows, context):
    return [dict(record_id=row.record_id, side=row.punch_type, source=row.source_system,
                 occurred_at=context.records[row.record_id][0].isoformat())
            for row in sorted(rows, key=lambda row: row.record_id)]


def punch_only(day, rows, shift, scene, context):
    if shift.is_cross_day or any(not 0 <= row.punch_minute < 1440 for row in rows):
        raise ValueError('跨夜加班需要核对相邻班次和打卡归属，当前时区加班先保留原记录。')
    actual, incomplete = _actual_intervals(rows, shift, context)
    rests = _local_intervals(day, context.local_timezone,
        [(segment.start_minute, segment.end_minute) for segment in shift.segments if segment.kind == 'rest'])
    net = subtract(actual, rests)
    planned = scheduled_utc_intervals(day, shift, context.local_timezone) if scene == 'workday' else []
    actual_elapsed, planned_elapsed = _elapsed(net), _elapsed(planned)
    raw = max(timedelta(), actual_elapsed - planned_elapsed) // timedelta(minutes=1)
    note = '按已核对的实际打卡时刻计时，剔除班次休息。工作日扣除该班次的实际应出勤时长，再采用当日的加班规则。'
    if incomplete:
        note += '部分打卡没有成对，未计入无法核对的时段。'
    return dict(policy=POLICY, judge_mode='punch_only', raw_minutes=raw,
                group_timezone_history_id=context.history_id, local_timezone=context.local_timezone,
                timezone_history=list(context.history_basis), punch_incomplete=incomplete,
                punch_utc_intervals=_serialize(actual), net_punch_utc_intervals=_serialize(net),
                rest_utc_intervals=_serialize(rests), planned_utc_intervals=_serialize(planned),
                punch_records=_punch_proof(rows, context),
                basis=note)


def _check_neighbors(day, masks, approved, tails, claimed, actual, ownership):
    occupied = {0: masks}
    for delta in (-1, 1):
        other = day + timedelta(days=delta)
        shift = ownership['shifts'][delta]
        history, raw_cards = ownership['time_neighbors'][delta]
        if history is None and (shift.segments or raw_cards):
            raise ValueError('相邻班次缺少可核对的排班时区，请先核对跨夜加班归属。')
        occupied[delta] = _local_intervals(other, history.timezone, overtime_duration.shift_spans(shift)) if history else []
        if intersect(occupied[delta], claimed):
            raise ValueError('加班时段涉及相邻班次，请先核对归属。')
        if raw_cards:
            neighbor = context_for_day(history, raw_cards, other)
            intervals, incomplete = _actual_intervals(ownership['punches'][delta], shift, neighbor)
            checked = approved + actual
            if intersect(intervals, checked) or (incomplete and any(
                start < item[0] < end for item in neighbor.records.values() for start, end in checked
            )):
                raise ValueError('相邻日期存在重叠或归属不明确的实际打卡，请先核对。')
    if any(intersect(occupied[a], occupied[b]) for a, b in ((-1, 0), (0, 1), (-1, 1))):
        raise ValueError('相邻日期排班互相重叠，请先核对后重新计算加班。')
    if intersect(approved, tails):
        raise ValueError('相邻日期的批准加班时段重叠，请先核对归属。')


def approved_overtime(mode, day, rows, shift, scene, context, source, ownership):
    if source['errors']:
        raise ValueError(source['errors'][0])
    requested = [record for record in source['records'] if record['status'] == 'approved']
    spans = [(record, overtime_duration.approval_span(record, day)) for record in requested]
    cross_day = (shift.is_cross_day or any(row.punch_minute >= 1440 for row in rows)
                 or any(start < 0 or end > 1440 or record.get('tail') for record, (start, end) in spans))
    if cross_day and (not ownership or ownership['token']['action'] != 'enabled'):
        raise ValueError('跨夜审批加班需要已启用的开始日归属方案，请由考勤管理员核对。')
    approval_only = mode == overtime_duration.APPROVAL_ONLY
    shorter = mode == overtime_duration.SHORTER
    masks = _local_intervals(day, context.local_timezone, overtime_duration.shift_spans(shift))
    excluded = masks if approval_only or shorter or scene == 'workday' else []
    approved, tails = [], []
    for record, (start, end) in spans:
        if record.get('tail'):
            history, _ = ownership['time_neighbors'][-1]
            if history is None:
                raise ValueError('加班开始日期缺少已确认的排班时区，请先核对。')
            tails.extend(_local_intervals(day, history.timezone, [(start, end)]))
        else:
            approved.extend(_local_intervals(day, context.local_timezone, [(start, end)]))
    approved = subtract(approved, excluded)
    actual, incomplete = ([], False)
    if (not approval_only or cross_day) and rows:
        actual, incomplete = _actual_intervals(rows, shift, context)
    eligible = subtract(actual, excluded)
    accepted = (approved if approval_only or shorter else intersect(approved, eligible))
    if cross_day:
        claimed = approved + eligible if shorter else accepted
        _check_neighbors(day, masks, approved, tails, claimed, actual, ownership)
    approved_minutes = _elapsed(approved) // timedelta(minutes=1)
    punch_minutes = _elapsed(eligible) // timedelta(minutes=1)
    raw = min(approved_minutes, punch_minutes) if shorter else _elapsed(accepted) // timedelta(minutes=1)
    note = ('按可信审批时段计时' if approval_only else '审批与实际打卡分别计时并取较短者' if shorter
            else '按可信审批时段和实际打卡的交集计时')
    return dict(policy=APPROVAL_POLICY, judge_mode=mode, raw_minutes=raw, approval_minutes=approved_minutes,
                punch_minutes=None if approval_only else punch_minutes, punch_incomplete=incomplete,
                group_timezone_history_id=context.history_id, local_timezone=context.local_timezone,
                timezone_history=list(context.history_basis), source_records=source['records'],
                approval_utc_intervals=_serialize(approved), punch_utc_intervals=_serialize(eligible),
                **({} if shorter else {'accepted_utc_intervals': _serialize(accepted)}),
                cross_day=cross_day, **({'ownership': ownership['token']} if ownership else {}),
                punch_records=_punch_proof(rows, context) if not approval_only or cross_day else [],
                basis=note + '，采用排班日已登记的时区和当日生效的加班规则。')
