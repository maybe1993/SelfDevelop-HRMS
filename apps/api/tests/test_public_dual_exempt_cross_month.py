"""外出+出差并存、仅假别豁免、单侧卡的跨月计算专项；不冒充审批权限验收。"""
from copy import deepcopy
from datetime import date

import pytest
from sqlalchemy import select

from app.models.attendance import DailyAttendance, OutingRule
from app.models.exempt_version import AttendanceExemptVersion
from app.models.day_policy import AttendanceDayVersion
from app.services import public_outing_versions as reviews
from app.services.exempt_attendance_result import invalid, original
from tests.test_public_outing_preview import preview_sample, public, completion, requests_sample, sample
from tests.test_public_exempt_cross_month import (
    START, END, day_plan, unchanged_business,
    arrange_public_exempt_leave,
)


def good(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def days(s, eid, start, end):
    return (await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == eid,
        DailyAttendance.work_date.between(start, end)).order_by(DailyAttendance.work_date)
        .execution_options(populate_existing=True))).all()


async def activate(s, root, value):
    return good(await s.client.post(f"{root}/{value['id']}/actions", json=dict(
        checksum=value['digest'], expected_event_id=value['last_event_id'], action='enabled', reason='合成明确接替后核对')))


@pytest.mark.asyncio
@pytest.mark.parametrize(("start", "end"), [
    pytest.param(START, END, id="month-end"),
    pytest.param(date(2026, 12, 31), date(2027, 1, 1), id="year-end"),
])
async def test_cross_month_dual_public_union_respects_selected_leave_and_single_cards(preview_sample, start, end):
    s = preview_sample
    # 复用已受测的可信来源计算准备；这里的批准身份仍由原夹具提供，不是实际审批登录验收。
    await arrange_public_exempt_leave(s, start, end)
    eid = s.people[0].id
    raw_before = {r.work_date: deepcopy(original(r)) for r in await days(s, eid, start, end)}
    trip = OutingRule(name='合成跨月并存出差', kind='trip', scope_type='all', status='active',
        punch_required=False, count_rest_days=False, min_minutes=30, step_minutes=30, max_minutes=60)
    s.db.add(trip)
    await s.db.commit()
    # 两天均有真实可信出差批准，且各与当日外出、请假重叠；不直接写已批准业务行。
    await s.approved('business_trip', time_mode='specified', start_date=str(start), end_date=str(start),
        start_time='09:15', end_time='10:45')
    await s.approved('business_trip', time_mode='specified', start_date=str(end), end_date=str(end),
        start_time='10:15', end_time='11:45')
    reviewed = good(await s.client.post('/api/v1/attendance/public-outing-rule-versions', json=dict(
        source_id=trip.id, expected_digest=reviews.digest(reviews.snapshot(trip)), employee_ids=[eid],
        effective_from=str(start), effective_to=str(end))), 201)
    trip_day, trip_event = await day_plan(s, eid, 'business_trip', start, end)
    public_root = '/api/v1/attendance/public-attendance'
    old_public = next(r for r in good(await s.client.get(public_root)) if r['state'] == 'enabled' and r['employee_ids'] == [eid] and r['start_date'] == str(start) and r['end_date'] == str(end))
    combined = good(await s.client.post(public_root, json=dict(name='合成跨月外出出差共同出勤',
        replaces_id=old_public['id'], outing=dict(rule_id=old_public['outing_rule_id'],
            expected_rule_digest=old_public['snapshot']['outing_rule_digest'], day_id=old_public['outing_day_id'],
            expected_day_digest=old_public['snapshot']['outing_day_digest'], event_id=old_public['outing_event_id']),
        trip=dict(rule_id=reviewed['id'], expected_rule_digest=reviewed['digest'], day_id=trip_day['id'],
            expected_day_digest=trip_day['digest'], event_id=trip_event), employee_ids=[eid],
        start_date=str(start), end_date=str(end))), 201)
    combined = await activate(s, public_root, combined)
    exempt_root = '/api/v1/attendance/exempt-execution'
    current_exempt = next(r for r in good(await s.client.get(exempt_root)) if r['state'] == 'enabled' and r['employee_ids'] == [eid] and r['start_date'] == str(start) and r['end_date'] == str(end))
    before = await unchanged_business(s)

    async def check(actual, deducted, credit, version_id):
        for _ in range(2):
            result = good(await s.client.post('/api/v1/attendance/calculate', json=dict(
                employee_ids=[eid], start_date=str(start), end_date=str(end), use_schedule=True)))
            assert result['computed_days'] == 2
            rows = await days(s, eid, start, end)
            assert [r.work_date for r in rows] == [start, end]
            for row in rows:
                assert original(row) == raw_before[row.work_date]
                assert not invalid(row)
                value = row.public_result
                assert value['actual_minutes'] == actual and value['leave_minutes'] == deducted
                assert value['unproved_minutes'] == 375
                assert value['actual_minutes'] + value['leave_minutes'] + value['unproved_minutes'] == 480
                assert value['is_missing_punch'] and not value['is_absent'] and not value['is_full_attendance']
                assert row.public_basis['execution_version_id'] == combined['id']
                assert row.exempt_basis['execution_version_id'] == version_id
                assert row.public_basis['day']['punch_exempt'] is False
                coverage = row.public_basis['day']['coverage']
                assert coverage['outing_trip_overlap_minutes'] == 15
                assert coverage['public_minutes'] == 45 and coverage['punch_minutes'] == 0
                assert coverage['exempt_leave_minutes'] == credit and coverage['deducted_leave_minutes'] == deducted
                assert {v['kind'] for v in row.public_basis['day']['public_sources']} == {'outing', 'business_trip'}
            assert await unchanged_business(s) == before
        for day in [start, end]:
            own = good(await s.client.get('/api/v1/my/attendance/summary', params=dict(period=day.strftime('%Y-%m'))))
            row = next(r for r in own['days'] if r['work_date'] == str(day))
            assert row['attendance_result']['actual_minutes'] == actual
            assert row['attendance_result']['leave_minutes'] == deducted
            assert row['attendance_result']['unproved_minutes'] == 375

    # 选中该假别：外出与出差并集45分钟，豁免请假60分钟；剩余375分钟仍待补依据。
    await check(105, 0, 60, current_exempt['id'])
    # 另存并明确接替为未选该假别，仍不豁免打卡。原请假、额度和批准不改。
    old_review = await s.db.get(AttendanceExemptVersion, current_exempt['rule_version_id'])
    source_view = good(await s.client.get(f'/api/v1/attendance/exempt-review-versions/sources/{old_review.source_id}'))
    no_leave_credit = good(await s.client.post('/api/v1/attendance/exempt-review-versions', json=dict(
        source_id=old_review.source_id, expected_digest=source_view['digest'], employee_ids=[eid],
        effective_from=str(start), effective_to=str(end), policy=dict(punch_exempt=False, leave_type_keys=[],
            expected_catalog_digest=source_view['catalog_digest']))), 201)
    selected_day = await s.db.get(AttendanceDayVersion, current_exempt['day_version_id'])
    replacement = good(await s.client.post(exempt_root, json=dict(name='合成未选该假别的接替版本',
        replaces_id=current_exempt['id'], rule_version_id=no_leave_credit['id'], expected_rule_digest=no_leave_credit['digest'],
        day_version_id=current_exempt['day_version_id'], expected_day_digest=selected_day.digest,
        day_event_id=current_exempt['day_event_id'], employee_ids=[eid], start_date=str(start), end_date=str(end))), 201)
    replacement = await activate(s, exempt_root, replacement)
    await check(45, 60, 0, replacement['id'])
    assert next(v for v in good(await s.client.get(public_root)) if v['id'] == old_public['id'])['state'] == 'replaced'
    assert next(v for v in good(await s.client.get(exempt_root)) if v['id'] == current_exempt['id'])['state'] == 'replaced'
    assert await unchanged_business(s) == before
