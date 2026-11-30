"""正常入职日期入库后以UTC读取，仍须按上海日历核对年薪。"""
from datetime import date,datetime
from decimal import Decimal as D
from types import SimpleNamespace as N
import pytest
from app.services.annual_payment_projection import year_entitlement


def profile(start):
 return N(id=1,effective_from=date.fromisoformat(start),status='active',currency='CNY',monthly_salary=None,annual_salary=D('120000'),annual_payout_mode='quarterly',monthly_payout_ratio=D(0))


@pytest.mark.parametrize('hire,leave,start,year,total',[
 ('2026-10-31T16:00:00+00:00','2026-11-01T16:00:00+00:00','2026-11-01',2026,'666.67'),
 ('2025-12-31T16:00:00+00:00','2026-01-01T16:00:00+00:00','2026-01-01',2026,'645.16'),
 ('2026-01-01T00:00:00+00:00','2026-02-28T16:00:00+00:00','2026-01-01',2026,'20322.58'),
 ('2026-11-01T00:00:00+00:00','2026-11-02T00:00:00+00:00','2026-11-01',2026,'666.67'),
 ('2026-11-01T00:00:00+08:00','2026-11-02T00:00:00+08:00','2026-11-01',2026,'666.67'),
])
def test_employment_calendar_not_utc_date(hire,leave,start,year,total):
 person=N(hire_date=datetime.fromisoformat(hire),leave_date=datetime.fromisoformat(leave),status='left')
 assert year_entitlement(person,[profile(start)],year)['concentrated_total']==D(total)
