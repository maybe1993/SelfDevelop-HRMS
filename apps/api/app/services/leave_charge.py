"""连续请假区间的纯函数折算；年度账本保留六位小数。"""
import hashlib,json
from datetime import date,timedelta
from decimal import Decimal,ROUND_HALF_UP
from app.services.attendance_rules import Shift,ShiftSegment
from app.services.leave_work_minutes import work_intervals,split_work_break,union_intervals
from app.services.request_contract import minute

PRECISION=Decimal('.000001')

from app.services.shift_definition import shift_from_row

def bounds(detail):
    return (date.fromisoformat(detail['start_date']).toordinal()*1440+minute(detail.get('start_time','00:00')),
            date.fromisoformat(detail['end_date']).toordinal()*1440+minute(detail.get('end_time','24:00'),True))

def calculate_charge(detail,mode,shifts,*,actual_year_split=False, hourly_quota=False):
    """按班次净工时折算，可把夜班跨年的工时分到实际发生年度。"""
    a,b=bounds(detail)
    if b<=a:raise ValueError('请假结束时间必须晚于开始时间')
    first,last=date.fromisoformat(detail['start_date']),date.fromisoformat(detail['end_date'])
    if (last-first).days>366:raise ValueError('一次请假不能跨越超过366天，请分段申请')
    years={};minutes=0;basis=[];segments=[];year_minutes={}
    if mode=='natural_day':
        d=first
        while d<=last:
            x,y=max(a,d.toordinal()*1440),min(b,(d.toordinal()+1)*1440)
            if y>x:
                years[d.year]=years.get(d.year,Decimal(0))+Decimal(y-x)/Decimal(1440)
                year_minutes[d.year]=year_minutes.get(d.year,0)+y-x
                minutes+=y-x;segments.append((x,y))
            d+=timedelta(days=1)
    elif mode=='workday':
        # 查询前一天排班，才能覆盖从次日凌晨开始的夜班请假。
        d=first-timedelta(days=1)
        while d<=last:
            shift=shifts.get(d)
            if shift is None:
                if d>=first:raise ValueError(f'{d}没有有效排班，请先补齐工作班或休息班')
                d+=timedelta(days=1);continue
            intervals=work_intervals(shift)
            basis.append([d.isoformat(),intervals])
            total=sum(y-x for x,y in intervals)
            parts=[]
            for x,y in intervals:
                x,y=x+d.toordinal()*1440,y+d.toordinal()*1440
                x,y=max(a,x),min(b,y)
                if y>x:parts.append((x,y))
            occupied=sum(y-x for x,y in union_intervals(parts))
            if occupied:
                if actual_year_split:
                    for x,y in union_intervals(parts):
                        while x<y:
                            year=date.fromordinal(x//1440).year
                            stop = y
                            if date.fromordinal((y-1)//1440).year != year:
                                stop = date(year+1,1,1).toordinal()*1440
                            years[year]=years.get(year,Decimal(0))+Decimal(stop-x)/Decimal(total)
                            year_minutes[year]=year_minutes.get(year,0)+stop-x
                            x=stop
                else:
                    years[d.year]=years.get(d.year,Decimal(0))+Decimal(occupied)/Decimal(total)
                    year_minutes[d.year]=year_minutes.get(d.year,0)+occupied
                minutes+=occupied;segments+=parts
            d+=timedelta(days=1)
        # 重叠排班不能让同一段请假重复折算。
        if sum(y-x for x,y in union_intervals(segments))!=minutes:raise ValueError('排班工作时段重叠，请先核对排班')
    else:raise ValueError('假别的天数计算方式无效，请联系管理员核对')
    if minutes==0:raise ValueError('所选时段没有需要请假的时间，请核对排班和起止时间')
    allocations={str(y):format(n.quantize(PRECISION,rounding=ROUND_HALF_UP),'f') for y,n in sorted(years.items()) if n>0}
    data={'mode':mode,'interval':[a,b],'allocations':allocations,'minutes':minutes,'basis':basis}
    if hourly_quota:
        data['quota_allocations'] = {str(year): format((Decimal(n) / Decimal(480)).quantize(
            PRECISION, rounding=ROUND_HALF_UP), 'f') for year, n in sorted(year_minutes.items())}
    data['fingerprint']=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    data['days']=format(sum(Decimal(v) for v in allocations.values()),'f')
    return data
