"""仅打卡加班使用已核对的 UTC 卡和排班，普通出勤独立计算。"""
from datetime import datetime, time, timedelta

from app.core.attendance_timezones import local_to_utc
from app.services.daily_time_intervals import scheduled_utc_intervals, subtract
from app.services.irregular_attendance import actual_pairs


POLICY = 'attendance-ot-punch-utc-v1'


def _elapsed(intervals):
    return sum((end - start for start, end in intervals), timedelta())


def _serialize(intervals):
    return [[start.isoformat(), end.isoformat()] for start, end in intervals]


def punch_only(day, rows, shift, scene, context):
    if shift.is_cross_day or any(not 0 <= row.punch_minute < 1440 for row in rows):
        raise ValueError('跨夜加班需要核对相邻班次和打卡归属，当前时区加班先保留原记录。')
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
    anchor = datetime.combine(day, time())
    rests = [(local_to_utc(anchor + timedelta(minutes=segment.start_minute), context.local_timezone),
              local_to_utc(anchor + timedelta(minutes=segment.end_minute), context.local_timezone))
             for segment in shift.segments if segment.kind == 'rest']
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
                punch_records=[dict(record_id=row.record_id, side=row.punch_type, source=row.source_system,
                    occurred_at=context.records[row.record_id][0].isoformat()) for row in sorted(rows, key=lambda row: row.record_id)],
                basis=note)
