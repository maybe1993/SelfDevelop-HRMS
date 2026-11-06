"""请假连续区间与班次净工作段求交集；不修改额度天数。"""
from dataclasses import dataclass
from datetime import date
from app.services.attendance_rules import Shift,ShiftSegment

@dataclass(frozen=True)
class LeaveInterval:
    start_date: date
    end_date: date
    start_minute: int
    end_minute: int

def union_intervals(intervals):
    out=[]
    for start,end in sorted((a,b) for a,b in intervals if b>a):
        if out and start<=out[-1][1]:out[-1]=(out[-1][0],max(out[-1][1],end))
        else:out.append((start,end))
    return out

def split_work_break(start,end,break_start=None,break_end=None):
    """将夜班和休息段展开到班次开始日的分钟轴，避免次日休息漏扣。"""
    if end<=start:end+=1440
    if break_start is None or break_end is None or break_end<=break_start:
        return [ShiftSegment(start,end,'work')]
    if break_start<start and end>1440:break_start+=1440;break_end+=1440
    bs,be=max(start,break_start),min(end,break_end)
    if be<=bs:return [ShiftSegment(start,end,'work')]
    out=[]
    if bs>start:out.append(ShiftSegment(start,bs,'work'))
    out.append(ShiftSegment(bs,be,'rest'))
    if be<end:out.append(ShiftSegment(be,end,'work'))
    return out

def work_intervals(shift: Shift):
    """按首个工作段确定开始日；时钟回绕的后续段归到次日。"""
    work=[s for s in shift.segments if s.kind=='work']
    if not work:return []
    anchor=work[0].start_minute
    def expand(s):
        a,b=s.start_minute,s.end_minute
        if a<anchor:a+=1440;b+=1440
        if b<=a:b+=1440
        return a,b
    rests=union_intervals([expand(s) for s in shift.segments if s.kind=='rest'])
    out=[]
    for a,b in union_intervals([expand(s) for s in work]):
        parts=[(a,b)]
        for x,y in rests:
            next_parts=[]
            for c,d in parts:
                if y<=c or x>=d:next_parts.append((c,d));continue
                if c<x:next_parts.append((c,x))
                if y<d:next_parts.append((y,d))
            parts=next_parts
        out+=parts
    return out

def leave_intervals_on_axis(work_date: date, leaves: list[LeaveInterval]):
    for r in leaves:
        a=(r.start_date-work_date).days*1440+r.start_minute
        b=(r.end_date-work_date).days*1440+r.end_minute
        if b<=a:raise ValueError('请假起止时间无效，请先核对原记录')
        yield a,b


def leave_minutes_for_shift(work_date: date,shift: Shift,leaves: list[LeaveInterval]):
    intervals = union_intervals(leave_intervals_on_axis(work_date, leaves))
    return sum(max(0,min(b,y)-max(a,x)) for a,b in work_intervals(shift) for x,y in intervals)


def intersecting_leave_intervals(work_date: date, shift: Shift, leaves: list[LeaveInterval]):
    """保留实际参与该排班净工时计算的原始时间边界。"""
    work = work_intervals(shift)
    return sorted((start, end) for start, end in leave_intervals_on_axis(work_date, leaves)
                  if any(start < work_end and end > work_start for work_start, work_end in work))
