"""阻止按人天查询时区；单一生效日映射和真实日报 SQL 数量分别核对。"""
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from app.services.daily_time_intervals import history_records, history_token, history_tokens
from tests.test_daily_timezone_http import timezone_daily  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401


class HistoryDatabase:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    async def scalars(self, statement):
        self.queries.append(statement)
        return SimpleNamespace(all=lambda: self.rows)


@pytest.mark.asyncio
async def test_bulk_lookup_uses_one_query_and_selects_per_employee_effective_date():
    def row(key, employee, day, zone):
        return SimpleNamespace(id=key, employee_id=employee, group_id=7,
                               effective_date=day, timezone=zone)
    old = row(1, 31, date(2026, 10, 29), 'America/New_York')
    next_day = row(2, 31, date(2026, 11, 1), 'Europe/London')
    other = row(3, 32, date(2026, 10, 31), 'UTC+8')
    rows = [old, next_day, other]
    db = HistoryDatabase(rows)
    first, last = date(2026, 10, 30), date(2026, 11, 2)
    values = await history_records(db, [31, 32, 33], first, last)
    assert len(db.queries) == 1
    assert values[31, date(2026, 10, 31)] is old
    assert values[31, date(2026, 11, 1)] is next_day
    assert values[32, date(2026, 11, 2)] is other
    assert (32, first) not in values
    assert all(employee != 33 for employee, _ in values)
    tokens = await history_tokens(db, [31, 32, 33], first, last)
    assert len(db.queries) == 2
    assert tokens == {key: history_token(value) for key, value in values.items()}


@pytest.mark.asyncio
async def test_no_records_still_one_query_and_no_people_no_query():
    db = HistoryDatabase([])
    assert await history_records(db, list(range(1, 5001)), date(2026, 10, 1), date(2026, 10, 31)) == {}
    assert len(db.queries) == 1
    assert await history_records(db, [], date(2026, 10, 1), date(2026, 10, 31)) == {}
    assert len(db.queries) == 1


@pytest.mark.asyncio
async def test_real_month_end_route_does_not_query_history_once_per_day(timezone_daily):
    s = timezone_daily
    days = [date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1)]
    for day in days:
        offset = '-05:00' if day.month == 11 else '-04:00'
        await s.prepare(day, 'day', [('punch_in', f'{day}T09:00:00{offset}'),
                                    ('punch_out', f'{day}T18:00:00{offset}')])
    engine = s.factory.kw['bind'].sync_engine
    statements = []
    def capture(connection, cursor, statement, parameters, context, executemany):
        lowered = statement.lower()
        if lowered.lstrip().startswith('select') and 'from attendance_group_timezone_history' in lowered:
            statements.append(statement)
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        response = await s.client.post('/api/v1/attendance/calculate', json=dict(
            employee_ids=s.ids[:2], start_date=str(days[0]), end_date=str(days[-1]), use_schedule=True))
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    assert response.status_code == 200, response.text
    assert response.json()['computed_days'] == 3
    # 一次用于输入摘要，一次用于实际计算；不是三天各查一次。
    assert len(statements) == 2, statements
