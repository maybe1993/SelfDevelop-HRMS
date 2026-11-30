"""任职日历日期支持不同读取时区与历史纯日期。"""
from datetime import date, datetime
import pytest
from app.core.employment_dates import employment_day


@pytest.mark.parametrize('value,expected',[
    (datetime.fromisoformat('2026-10-31T16:00:00+00:00'),date(2026,11,1)),
    (datetime.fromisoformat('2025-12-31T16:00:00+00:00'),date(2026,1,1)),
    (datetime.fromisoformat('2026-10-31T11:00:00-05:00'),date(2026,11,1)),
    (datetime.fromisoformat('2026-11-01T00:00:00+08:00'),date(2026,11,1)),
    (datetime(2026,11,1),date(2026,11,1)),
    (date(2026,11,1),date(2026,11,1)),
])
def test_same_business_date_across_representations(value,expected):
    assert employment_day(value)==expected


@pytest.mark.parametrize('value',[None,'2026-11-01',1])
def test_incomplete_dates_are_not_guessed(value):
    with pytest.raises(ValueError):employment_day(value)
