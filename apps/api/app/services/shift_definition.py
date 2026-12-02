"""班次唯一转换入口；只接收当前引擎可以一致执行的定义。"""
import json
import re
from app.services.attendance_rules import Shift, ShiftSegment
from app.services.leave_work_minutes import work_intervals

VERSION = 'shift-definition-v2'


def _number(value):
    if type(value) is not int or not 0 <= value <= 2880:
        raise ValueError('班次时间无效，请核对日期和时间')
    return value


def _clock(value):
    if not isinstance(value,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d|24:00',value):
        raise ValueError('班段时间请填写00:00至24:00，不能缺少起止时间')
    h,m=map(int,value.split(':'));return h*60+m


def _span(start,end,anchor):
    if start < anchor:start+=1440
    if end<=start % 1440:end+=1440
    if end<=start:end+=1440
    if start<anchor or end>anchor+1440 or end<=start:
        raise ValueError('一个班次须在开始后24小时内结束，请拆分并核对班段')
    return start,end


def shift_from_row(row):
    kind=getattr(row,'shift_kind','fixed')
    if kind not in ('fixed','flexible','free','rest'):
        raise ValueError('班次类型无法识别，请重新选择')
    flex = getattr(row, 'flexible_minutes', 0)
    if kind == 'flexible' and (type(flex) is not int or not 1 <= flex <= 480):
        raise ValueError('请填写允许延后到岗的分钟数，范围为 1 至 480 分钟')
    if kind != 'flexible' and flex:
        raise ValueError('只有弹性班可以设置允许延后到岗的分钟数')
    so,eo=getattr(row,'start_day_offset',0) or 0,getattr(row,'end_day_offset',0) or 0
    if type(so) is not int or so!=0 or type(eo) is not int or eo not in (0,1):
        raise ValueError('暂只支持当天开始、当天或次日结束的班次，请核对日期归属')
    raw=getattr(row,'segments',None)
    if raw is None and getattr(row,'segments_json',None):
        try:raw=json.loads(row.segments_json)
        except (ValueError,TypeError):raise ValueError('班段资料无法读取，请重新核对班次') from None
    if raw is not None and (not isinstance(raw,list) or len(raw)>10):
        raise ValueError('班段资料格式有误，最多填写10段')
    if kind=='rest':
        if raw:raise ValueError('休息班不能同时设置工作班段，请先清空班段')
        return Shift(code=row.code,name=row.name,segments=(),day_type='rest')
    blocks=[];rests=[]
    if raw:
        anchor=None
        for segment in raw:
            if not isinstance(segment,dict) or set(segment)-{'start','end','kind','punch'}:
                raise ValueError('班段资料格式有误，请核对起止时间和类型')
            if segment.get('kind','work') not in ('work','rest'):
                raise ValueError('班段类型只能为工作或休息')
            if segment.get('punch','required')!='required':
                raise ValueError('可选或免打卡班段尚未支持计算，请改为必须打卡')
            a,b=_clock(segment.get('start')),_clock(segment.get('end'))
            if a==b:raise ValueError('班段起止时间不能相同')
            if anchor is None:
                if segment.get('kind','work')!='work' or a>=1440:
                    raise ValueError('首段必须是当天开始的工作段')
                anchor=a
            a,b=_span(a,b,anchor)
            (blocks if segment.get('kind','work')=='work' else rests).append((a,b))
        if so or eo:
            raise ValueError('多班段请按开始顺序填写跨夜时间，不要同时设置日期偏移')
        if blocks!=sorted(blocks):raise ValueError('工作班段请按实际开始时间先后填写')
    else:
        a,b=_number(row.start_minute),_number(row.end_minute)
        if a>=1440:raise ValueError('班次须在排班当天开始，请核对上班时间')
        if b<1440 and eo==1:b+=1440
        elif b<a:b+=1440
        if b<=a or b-a>1440:raise ValueError('班次起止时间须不同，且不能超过24小时')
        blocks=[(a,b)]
        bs,be=getattr(row,'break_start_minute',None),getattr(row,'break_end_minute',None)
        if (bs is None)!=(be is None):raise ValueError('休息时间的开始和结束必须同时填写')
        if bs is not None:
            bs,be=_number(bs),_number(be)
            if bs==be:raise ValueError('休息起止时间不能相同')
            if bs<a and b>1440:bs+=1440
            if be<=bs:be+=1440
            rests=[(bs,be)]
    for i,(a,b) in enumerate(blocks):
        if i and a<blocks[i-1][1]:raise ValueError('工作班段不能重叠，请先核对班次')
    start,end=blocks[0][0],blocks[-1][1]
    if end-start>1440:raise ValueError('一个班次不能跨越超过24小时')
    if any(a<start or b>end for a,b in rests):raise ValueError('休息时间必须在班次起止之间')
    ordered=sorted(rests)
    if any(ordered[i][0]<ordered[i-1][1] for i in range(1,len(ordered))):
        raise ValueError('休息班段不能重叠，请先核对班次')
    temp=Shift(row.code,row.name,tuple(ShiftSegment(a,b,k) for k,parts in [('work',blocks),('rest',rests)] for a,b in parts))
    net=work_intervals(temp)
    if not net:raise ValueError('固定班至少需要一个有效工作时段')
    # 间隔也明确为休息，日报实际工时和额度使用同一组净工作段。
    normalized=[];cursor=start
    for a,b in net:
        if a>cursor:normalized.append(ShiftSegment(cursor,a,'rest'))
        normalized.append(ShiftSegment(a,b,'work'));cursor=b
    if cursor<end:normalized.append(ShiftSegment(cursor,end,'rest'))
    return Shift(row.code,row.name,tuple(normalized),'workday', flexible_minutes=flex,
                 irregular=kind == 'free', punch_required=getattr(row, 'punch_required', True) is not False)


def require_assignable(rows):
    for row in rows:
        if row.status!='active':raise ValueError('班次已停用，请选择启用且可计算的班次')
        shift_from_row(row)
