"""不定时班按实际相邻的上下班卡分段。每张卡最多使用一次。"""
from app.services.overtime_intervals import subtract


def pairs(shift, events):
    # 相同方向、同一分钟重复上报，只计一次。在同一分钟交接时先下班再上班。
    # 旧夜班卡可能使用钟表时间；与归属本排班日的凌晨卡统一到次日分钟。
    start = next(s.start_minute for s in shift.segments if s.kind == 'work')
    ordered = set()
    for minute, side in events:
        if side not in ('punch_in', 'punch_out') or type(minute) is not int or not 0 <= minute <= 2880:
            raise ValueError('打卡方向或时间不完整，请先核对原卡')
        if shift.is_cross_day and minute < start:
            minute += 1440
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


def net_intervals(shift, spans):
    rests = [(s.start_minute, s.end_minute) for s in shift.segments if s.kind == 'rest']
    return subtract(spans, rests)
