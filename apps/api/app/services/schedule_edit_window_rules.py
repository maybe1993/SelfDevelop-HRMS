"""排班修改期限的日期计算；不访问数据库，也不取客户端时间。"""
from calendar import monthrange
from datetime import date,datetime,timedelta
from zoneinfo import ZoneInfo

SUPPORTED={'this_month':'本月及以后','last_month':'上月及以后',
           'next_n_days':'提前N天','day_of_month':'每月指定日截止'}
TIMEZONE='Asia/Shanghai'


def operation_day(moment,zone=TIMEZONE):
    if not isinstance(moment,datetime) or moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('操作时间无法核对，请联系管理员')
    if zone!=TIMEZONE:
        raise ValueError('该检查版本的时区尚未支持，请联系管理员核对')
    return moment.astimezone(ZoneInfo(zone)).date()


def validate_parameter(mode,days=None):
    if mode not in SUPPORTED:
        raise ValueError('排班修改期限方式无法核对，请联系管理员')
    if mode in ('next_n_days','day_of_month'):
        lower,upper=(0,92) if mode=='next_n_days' else (1,31)
        if type(days) is not int or not lower<=days<=upper:
            raise ValueError(f'请填写{lower}至{upper}的整数，排班修改期限参数无法核对')


def earliest_date(today,mode,days=None):
    validate_parameter(mode,days)
    if mode=='next_n_days':
        try:return today+timedelta(days=days)
        except OverflowError:raise ValueError('操作日期超出支持范围，请联系管理员') from None
    if mode=='this_month' or (mode=='day_of_month' and today.day>min(days,monthrange(today.year,today.month)[1])):
        return date(today.year,today.month,1)
    if today.year==1 and today.month==1:
        raise ValueError('操作日期超出支持范围，请联系管理员')
    return date(today.year-1,12,1) if today.month==1 else date(today.year,today.month-1,1)
