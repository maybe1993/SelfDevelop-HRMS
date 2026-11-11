"""周排班净工时预警的纯计算；所有分钟使用整数。"""
from datetime import timedelta
from decimal import Decimal,InvalidOperation

def monday(day):
    return day-timedelta(days=day.weekday())

def threshold(value):
    if not isinstance(value,str):raise ValueError('每周预警小时数无法核对，请联系管理员')
    try:n=Decimal(value)
    except InvalidOperation:raise ValueError('每周预警小时数无法核对，请联系管理员') from None
    if not n.is_finite() or not Decimal('0')<n<=Decimal('168') or n*10!=(n*10).to_integral_value():
        raise ValueError('每周预警请填写大于0、不超过168的小时数，最多一位小数')
    return int(n*60)

def summarize(minutes,limit,issues):
    if len(minutes)!=7 or any(v is not None and (type(v) is not int or v<0) for v in minutes):
        raise ValueError('周排班分钟无法核对')
    known=sum(v for v in minutes if v is not None)
    missing=sum(v is None for v in minutes)
    state='exceeded' if known>limit else 'needs_review' if missing or issues else 'ok'
    return dict(status=state,known_minutes=known,threshold_minutes=limit,missing_days=missing,
                known_hours=f'{Decimal(known)/60:.2f}',threshold_hours=f'{Decimal(limit)/60:.2f}')
