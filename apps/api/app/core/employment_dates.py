"""任职日期按上海日历读取，数据库时区不改变入职和离职日期。"""
from datetime import date, datetime
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo('Asia/Shanghai')


def employment_day(value: date | datetime) -> date:
    """带时区时间先换算；纯日期和未带时区的历史日历时间保持原日期。"""
    if isinstance(value, datetime):
        return value.astimezone(SHANGHAI).date() if value.tzinfo is not None else value.date()
    if isinstance(value, date):
        return value
    raise ValueError('任职日期不完整，请先核对入职和离职日期')
