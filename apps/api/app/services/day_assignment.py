"""明确考勤日的相邻班次与卡片核对；不挪动原始卡，不猜测次日时间。"""
from app.services.attendance_calc import pair_punches
from app.services.overtime_intervals import merge


def schedule_spans(shifts):
    spans={delta:merge([(delta*1440+s.start_minute,delta*1440+s.end_minute)
                        for s in shift.segments]) for delta,shift in shifts.items()}
    for x in spans:
        for y in spans:
            if x>=y:continue
            if any(min(b,d)>max(a,c) for a,b in spans[x] for c,d in spans[y]):
                raise ValueError('相邻日期排班重叠，本次整批未重算，请先核对班次')
    return spans


def punch_frames(punches, *, verified_target_order=False):
    frames={};known={}
    for delta,cards in punches.items():
        for p in cards:
            if p.punch_type not in ('punch_in','punch_out') or type(p.punch_minute) is not int or not 0<=p.punch_minute<=2880:
                raise ValueError('打卡类型或跨日分钟无法确认，请先核对原记录')
        a,b=pair_punches(cards)
        if a is not None and (a>=1440 or a<0):
            raise ValueError('上班卡归属不明确，请先核对考勤日期')
        if a is not None and b is not None:
            if delta == 0 and verified_target_order and a >= b:
                # 回拨时真实顺序已经核对；相邻排班仍按当地钟点保守核对重叠。
                a, b = b, a
            elif not a<b<=a+1440:
                raise ValueError('上下班卡未明确展开为同一考勤日的24小时内区间，请先核对')
            frames[delta]=(delta*1440+a,delta*1440+b)
        known[delta]=[delta*1440+p.punch_minute for p in cards]
    if 0 in frames:
        a,b=frames[0]
        for delta in (-1,1):
            if delta in frames and min(b,frames[delta][1])>max(a,frames[delta][0]):
                raise ValueError('相邻考勤日打卡区间重叠，不能重复认领同一实际时段')
            if delta not in frames and any(a<t<b for t in known[delta]):
                raise ValueError('相邻日期存在归属不明的单侧打卡，请先核对')
    # 当前日缺一侧卡时也不能借邻日完整区间内的卡来补齐。
    for delta in (-1,1):
        if 0 not in frames and delta in frames and any(frames[delta][0]<t<frames[delta][1] for t in known.get(0,[])):
            raise ValueError('当前单侧打卡落入相邻考勤日区间，请先核对归属')
    return frames
