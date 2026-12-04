"""周期上限只读预览：使用原始时段并集，不反推四舍五入小时。"""
from datetime import date
from decimal import Decimal,InvalidOperation
from app.services.overtime_intervals import merge


def threshold(value):
    try:n=Decimal(value)
    except (InvalidOperation,TypeError,ValueError):raise ValueError('请设置大于0、不超过744小时的周期加班上限') from None
    if not n.is_finite() or not 0<n<=744 or n*10!=(n*10).to_integral_value():
        raise ValueError('周期加班上限最多一位小数，须大于0且不超过744小时')
    return int(n*60)


def spans(value,*,cross=False):
    if not isinstance(value,list):raise ValueError('缺少取整前的实际加班时段，请先核对计算规则并重算')
    result=[]
    for pair in value:
        if (not isinstance(pair,(list,tuple)) or len(pair)!=2 or any(type(x) is not int for x in pair) or
            not 0<=pair[0]<1440 or not pair[0]<pair[1]<=min(2880,pair[0]+1440) or not cross and pair[1]>1440):
            raise ValueError('实际加班原始时段无法核对，请先重新计算')
        result.append(pair)
    return merge(result)


def absolute(day,values):
    offset=day.toordinal()*1440
    return [[offset+a,offset+b] for a,b in values]


def minutes(values, *, scale=1):return sum(b-a for a,b in merge(values)) // scale


def summary(actual,applications,limit,issues,*,scale=1):
    a=minutes(actual);b=minutes(applications);both=minutes(actual+applications)
    a,b,overlap,both=a//scale,b//scale,(a+b-both)//scale,both//scale
    return dict(status='needs_review' if issues else 'exceeded' if both>limit else 'within_preview',
        actual_minutes=a,application_minutes=b,overlap_minutes=overlap,
        known_minutes=both,total_minutes=None if issues else both,threshold_minutes=limit,
        known_hours=f'{Decimal(both)/60:.2f}',threshold_hours=f'{Decimal(limit)/60:.2f}',
        issues=list(dict.fromkeys(issues)),known_exceeded=both>limit)


def cross_owner_conflict(groups):
    items=sorted(groups.items())
    return any(min(b,d)>max(a,c) for i,(day,values) in enumerate(items)
        for other,following in items[i+1:] if other!=day
        for a,b in merge(values) for c,d in merge(following))
