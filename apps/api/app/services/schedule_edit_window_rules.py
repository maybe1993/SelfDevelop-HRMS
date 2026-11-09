"""排班修改期限的日期计算；不访问数据库，也不取客户端时间。"""
from datetime import date,datetime
from zoneinfo import ZoneInfo

SUPPORTED={'this_month':'本月及以后','last_month':'上月及以后'}
TIMEZONE='Asia/Shanghai'


def operation_day(moment,zone=TIMEZONE):
    if not isinstance(moment,datetime) or moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('操作时间无法核对，请联系管理员')
    if zone!=TIMEZONE:
        raise ValueError('该检查版本的时区尚未支持，请联系管理员核对')
    return moment.astimezone(ZoneInfo(zone)).date()


def earliest_date(today,mode):
    if mode not in SUPPORTED:
        raise ValueError('该排班修改期限尚未支持，请选择本月及以后或上月及以后')
    if mode=='this_month':return date(today.year,today.month,1)
    if today.year==1 and today.month==1:
        raise ValueError('操作日期超出支持范围，请联系管理员')
    return date(today.year-1,12,1) if today.month==1 else date(today.year,today.month-1,1)
