"""周、月上限从已启用版本读取。员工填错加班类型也不能绕过排班日核对。"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.approval import FlowInstance, FlowNodeInstance
from app.models.attendance import HolidayCalendar, OvertimeRule, ShiftSchedule
from app.services.overtime_calendar_limits import windows
from app.services.rule_versions import digest, reviewed_source
from tests.test_attendance_freshness import basis
from tests.test_hs01_extension import expanded
from tests.test_hs01_scope import sample
from tests.test_overtime_execution import action
from tests.test_overtime_intervals import approved, add_new_york_time


def test_calendar_boundaries_follow_monday_and_calendar_month():
    caps = dict(max_minutes_per_week=120, max_minutes_per_month=240)
    assert list(windows(date(2028, 2, 29), caps)) == [
        ('本周', date(2028, 2, 28), date(2028, 3, 5), 120),
        ('本月', date(2028, 2, 1), date(2028, 2, 29), 240),
    ]
    assert list(windows(date(2027, 1, 1), caps))[0][1:3] == (date(2026, 12, 28), date(2027, 1, 3))


async def draft(s, week, month, mode='approval_n_punch_intersection', days=(1, 2, 8)):
    rule = await s.db.get(OvertimeRule, s.version['source_id'])
    rule.max_minutes_per_week = week
    rule.max_minutes_per_month = month
    rule.judge_mode = mode
    for day in days:
        s.db.add(ShiftSchedule(employee_id=s.eid, work_date=date(2030, 4, day), shift_id=s.shiftid))
    await s.db.commit()
    await s.db.refresh(rule)
    response = await s.client.post('/api/v1/attendance/rule-versions', json={
        'source_id': rule.id, 'expected_digest': digest(await reviewed_source(s.db, rule)),
        'effective_from': '2030-04-01', 'effective_to': '2030-04-30',
    })
    assert response.status_code == 201, response.text
    return response.json()


async def submit(s, day, start, end):
    return await s.client.post('/api/v1/my/requests', json={
        'request_type': 'overtime', 'title': '加班上限核对', 'request_id': str(uuid4()),
        'detail': {'ot_date': str(date(2030, 4, day)), 'start_time': f'{start:02}:00',
                   'end_time': f'{end:02}:00', 'hours': str(end-start), 'ot_kind': 'restday'},
    })


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['approval_n_punch_intersection', 'approval_only', 'approval_n_punch_min'])
async def test_week_month_union_and_withdraw(approved, mode):
    s = approved
    version = await draft(s, 120, 180, mode)
    enable = await action(s, version, 'enabled')
    assert enable.status_code == 200, enable.text
    first = await submit(s, 1, 18, 20)
    assert first.status_code == 201, first.text
    repeated = await submit(s, 1, 19, 20)
    assert repeated.status_code == 201, repeated.text
    row = await s.db.get(FlowInstance, repeated.json()['instance_id'])
    checks = row.form_snapshot['_overtime_cap_submit']['calendar_limits']
    assert [(r['threshold_minutes'], r['total_minutes']) for r in checks] == [(120, 120), (180, 120)]
    weekly = await submit(s, 2, 18, 19)
    assert weekly.status_code == 409 and '本周' in weekly.text
    next_week = await submit(s, 8, 18, 19)
    assert next_week.status_code == 201, next_week.text
    monthly = await submit(s, 8, 19, 20)
    assert monthly.status_code == 409 and '本月' in monthly.text
    cancel = await s.client.post(f"/api/v1/my/requests/{first.json()['instance_id']}/withdraw", json={})
    assert cancel.status_code == 200, cancel.text
    assert (await submit(s, 8, 19, 20)).status_code == 201


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['approval_n_punch_intersection', 'approval_only', 'approval_n_punch_min'])
async def test_final_approval_rechecks_after_rule_enabled(approved, mode):
    s = approved
    version = await draft(s, 60, 0, mode)
    submitted = await submit(s, 1, 18, 20)
    assert submitted.status_code == 201, submitted.text
    iid = submitted.json()['instance_id']
    enabled = await action(s, version, 'enabled')
    assert enabled.status_code == 200, enabled.text
    node = await s.db.scalar(select(FlowNodeInstance).where(FlowNodeInstance.instance_id == iid,
                                                           FlowNodeInstance.status == 'pending'))
    result = await s.client.post(f'/api/v1/my/todo/{node.id}/act', json={'action': 'approve'})
    assert result.status_code == 409 and '本周' in result.text, result.text
    instance = await s.db.get(FlowInstance, iid, populate_existing=True)
    assert instance.status == 'pending' and '_overtime_cap_approval' not in instance.form_snapshot


@pytest.mark.asyncio
async def test_overseas_week_month_bounds_merge_local_requests_that_are_next_day_in_utc(approved):
    s = approved
    # 2030-04-07 22:00 纽约在 UTC 属于下一周。版本和周上限仍按员工当地周日归属。
    await add_new_york_time(s, date(2030, 3, 1))
    s.db.add(HolidayCalendar(holiday_date=date(2030, 4, 7), kind='workday', year=2030, name='合成周日补班'))
    version = await draft(s, 120, 180, days=(1, 7, 8))
    enabled = await action(s, version, 'enabled')
    assert enabled.status_code == 200, enabled.text
    first = await submit(s, 7, 22, 24)
    assert first.status_code == 201, first.text
    overlap = await submit(s, 7, 23, 24)
    assert overlap.status_code == 201, overlap.text
    instance = await s.db.get(FlowInstance, overlap.json()['instance_id'])
    checks = instance.form_snapshot['_overtime_cap_submit']['calendar_limits']
    assert [(item['start_date'], item['end_date'], item['total_minutes']) for item in checks] == [
        ('2030-04-01', '2030-04-07', 120), ('2030-04-01', '2030-04-30', 120)]
    same_week = await submit(s, 1, 18, 19)
    assert same_week.status_code == 409 and '本周' in same_week.text
    next_week = await submit(s, 8, 19, 20)
    assert next_week.status_code == 201, next_week.text
    next_month_cap = await submit(s, 8, 20, 21)
    assert next_month_cap.status_code == 409 and '本月' in next_month_cap.text
