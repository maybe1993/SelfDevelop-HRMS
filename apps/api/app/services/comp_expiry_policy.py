"""按调休转入的归属日确定最后可用日期，截止当天仍可申请。"""
from calendar import monthrange
from datetime import date

ROLLING = 'rolling_months'


def validate(kind):
    mode = kind.comp_expiry_mode or ROLLING
    months = kind.expiry_months or 0
    if mode == ROLLING:
        if not 0 <= months <= 24:
            raise ValueError('调休期限最长为24个月，请重新选择。已有调休按原日期使用。')
    elif mode == 'year_end':
        return
    elif mode == 'period_end':
        if not 1 <= months <= 24:
            raise ValueError('请填写1至24个月的清零周期。')
    elif mode == 'designated_month':
        if months not in (12, 24):
            raise ValueError('指定月份清零可以选择每年或每两年一次。')
    else:
        raise ValueError('请选择调休清零方式。')
    if mode in ('period_end', 'designated_month'):
        if not kind.comp_expiry_month or not kind.comp_expiry_anchor_year:
            raise ValueError('请选择一个清零年份和月份，系统将据此推算每次清零日期。')


def expiry_date(kind, earned_day):
    validate(kind)
    mode = kind.comp_expiry_mode or ROLLING
    months = kind.expiry_months or 0
    if mode == 'year_end':
        return date(earned_day.year, 12, 31)
    current = earned_day.year * 12 + earned_day.month - 1
    if mode == ROLLING:
        if not months:
            return None
        year, month = divmod(current + months, 12)
        return date(year, month + 1, min(earned_day.day, monthrange(year, month + 1)[1]))
    anchor = kind.comp_expiry_anchor_year * 12 + kind.comp_expiry_month - 1
    year, month = divmod(current + (anchor - current) % months, 12)
    return date(year, month + 1, monthrange(year, month + 1)[1])
