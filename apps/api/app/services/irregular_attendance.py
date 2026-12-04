"""不定时班按实际相邻的上下班卡分段。每张卡最多使用一次。"""
from app.services.overtime_intervals import subtract


def pairs(events):
    # 相同方向、同一分钟重复上报，只计一次。在同一分钟交接时先下班再上班。
    # 跨夜次日实际卡应带展开后的分钟，不猜测缺失的日期。
    ordered = set()
    for minute, side in events:
        if side not in ('punch_in', 'punch_out') or type(minute) is not int or not 0 <= minute <= 2880:
            raise ValueError('打卡方向或时间不完整，请先核对原卡')
        ordered.add((minute, side == 'punch_in'))
    spans = []
    arrival = None
    unpaired = False
    for minute, is_arrival in sorted(ordered):
        if is_arrival:
            unpaired |= arrival is not None
            arrival = minute
        elif arrival is None:
            unpaired = True
        elif minute > arrival + 1440:
            raise ValueError('这对上下班卡相隔超过一天，请核对打卡日期和排班归属')
        else:
            spans.append((arrival, minute))
            arrival = None
    return spans, unpaired or arrival is not None or not spans


def actual_pairs(rows, context):
    """按真实时刻配对，同一时刻同向卡只采用一次。"""
    events = {(context.records[row.record_id][0], row.punch_type == 'punch_in'): row.punch_minute
              for row in rows}
    spans = []
    arrival = None
    unpaired = False
    for (instant, is_arrival), minute in sorted(events.items()):
        if is_arrival:
            unpaired |= arrival is not None
            arrival = (instant, minute)
        elif arrival is None:
            unpaired = True
        else:
            start, start_minute = arrival
            if minute - start_minute > 1440:
                raise ValueError('这对上下班卡相隔超过一个当地日，请核对打卡日期和排班归属。')
            spans.append((start, instant))
            arrival = None
    return spans, unpaired or arrival is not None or not spans


def net_intervals(shift, spans):
    rests = [(s.start_minute, s.end_minute) for s in shift.segments if s.kind == 'rest']
    return subtract(spans, rests)
