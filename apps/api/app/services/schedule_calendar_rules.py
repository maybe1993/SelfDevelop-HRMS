"""日历排班限制的逐日依据；不联网补节假日，不自动生成排班。"""
import json
from datetime import date,timedelta


def dates(start,end):
    if end<start or (end-start).days>370:
        raise ValueError('请按先后填写日期，单次最长371天')
    return [start+timedelta(days=i) for i in range((end-start).days+1)]


def numbers(value,minimum,maximum,label):
    if not isinstance(value,str) or not value.strip():
        raise ValueError(f'请先填写日历的{label}；没有固定休息请明确选择无固定休息')
    parts=value.replace('，',',').split(',')
    if any(not part.strip().isascii() or not part.strip().isdigit() for part in parts):
        raise ValueError(f'日历的{label}格式无法核对')
    result=[int(part.strip()) for part in parts]
    if any(not minimum<=i<=maximum for i in result) or len(set(result))!=len(result):
        raise ValueError(f'日历的{label}有重复或超出范围，请先核对')
    return sorted(result)


def capture(calendar,holidays,start,end):
    days=dates(start,end)
    kind=calendar.rest_kind
    if kind not in ('weekly','monthly','none'):
        raise ValueError('日历休息方式暂无法核对')
    weekly=numbers(calendar.rest_weekdays,0,6,'每周休息日') if kind=='weekly' else []
    monthly=numbers(calendar.rest_month_days,1,31,'每月休息日') if kind=='monthly' else []
    try:special=json.loads(calendar.special_dates or '[]')
    except (ValueError,TypeError):raise ValueError('日历特殊日期格式无法核对，请联系HR') from None
    if not isinstance(special,list):raise ValueError('日历特殊日期格式无法核对，请联系HR')
    overrides={}
    for item in special:
        if not isinstance(item,dict) or not isinstance(item.get('date'),str):
            raise ValueError('日历特殊日期缺少明确日期，请联系HR')
        try:day=date.fromisoformat(item['date'])
        except ValueError:raise ValueError('日历特殊日期的年月日无法核对') from None
        if not start<=day<=end:continue
        if type(item.get('to_rest')) is not bool or day in overrides:
            raise ValueError(f'{day} 的日历特殊安排有重复或缺少工作/休息选择')
        overrides[day]=item['to_rest']
    maintained={}
    for row in holidays:
        if not start<=row.holiday_date<=end:continue
        if row.kind not in ('holiday','workday') or row.year!=row.holiday_date.year or row.holiday_date in maintained:
            raise ValueError(f'{row.holiday_date} 的节假日或调休资料无法核对')
        maintained[row.holiday_date]=row
    result=[]
    for day in days:
        source_id=None
        if day in maintained:
            row=maintained[day];value='holiday' if row.kind=='holiday' else 'work'
            source='maintained';source_id=row.id
        elif day in overrides:value='rest' if overrides[day] else 'work';source='special'
        else:
            value='rest' if (kind=='weekly' and day.weekday() in weekly or kind=='monthly' and day.day in monthly) else 'work'
            source=kind
        result.append(dict(date=str(day),kind=value,source=source,source_id=source_id))
    return dict(calendar_id=calendar.id,rest_kind=kind,rest_weekdays=weekly,rest_month_days=monthly,
                special_dates=[dict(date=str(d),to_rest=v) for d,v in sorted(overrides.items())],
                holidays=[dict(id=r.id,date=str(d),kind=r.kind,year=r.year) for d,r in sorted(maintained.items())],days=result)


def restricted(kind,snapshot):
    return (kind=='rest' and snapshot['rest_day_no_rest_shift'] or
            kind=='holiday' and snapshot['holiday_no_rest_shift'])


def verify_frozen(value,start,end,calendar_id):
    if (value.get('blocked_shift_kind')!='work' or value.get('method')!='schedule_day' or
        any(type(value.get(k)) is not bool for k in ('rest_day_no_rest_shift','holiday_no_rest_shift')) or
        type(value.get('ot_day_rest_only',False)) is not bool or
        not(value['rest_day_no_rest_shift'] or value['holiday_no_rest_shift'] or value.get('ot_day_rest_only',False)) or
        value.get('ot_day_rest_only',False) and value.get('overtime_day_kinds')!=['rest','holiday']):
        raise ValueError('日历限制方向或检查内容无法核对')
    basis=value.get('calendar_basis')
    expected=dates(start,end)
    if (not isinstance(basis,dict) or basis.get('calendar_id')!=calendar_id or
        not isinstance(basis.get('days'),list) or len(basis['days'])!=len(expected)):
        raise ValueError('日历限制的逐日依据不完整，请联系管理员')
    for day,item in zip(expected,basis['days']):
        if (not isinstance(item,dict) or item.get('date')!=str(day) or
            item.get('kind') not in ('work','rest','holiday') or
            item.get('source') not in ('maintained','special','weekly','monthly','none')):
            raise ValueError('日历限制的逐日依据无法核对，请联系管理员')
