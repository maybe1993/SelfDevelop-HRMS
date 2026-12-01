"""跨月公出、只豁免假别及单侧卡的实际出勤组合；仅服务器隔离资料。"""
from copy import deepcopy
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.models.attendance import (
    AttendanceExempt, AttendanceChange, AttendanceSpecial, DailyAttendance, LeaveQuota,
    LeaveRecord, LeaveUsage, OutingRule, PunchRecord, ShiftSchedule,
)
from app.models.approval import (
    ApprovalBusinessEffect, FlowActionLog, FlowInstance, FlowNodeInstance, PublicOutingApprovalEffect,
)
from app.services.day_policy_rules import DEFAULTS
from app.services.exempt_attendance_result import invalid
from app.services import public_outing_versions as reviews
from tests.test_public_outing_preview import preview_sample, public, completion, requests_sample, sample

START = date(2026, 11, 30)
END = date(2026, 12, 1)


def good(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def unchanged_business(s):
    result = {}
    for model in [LeaveRecord, LeaveUsage, LeaveQuota, PunchRecord, ShiftSchedule, AttendanceSpecial,
                  AttendanceChange, FlowInstance, FlowNodeInstance, FlowActionLog,
                  ApprovalBusinessEffect, PublicOutingApprovalEffect]:
        rows = (await s.db.scalars(select(model).order_by(*model.__table__.primary_key.columns)
            .execution_options(populate_existing=True))).all()
        result[model.__tablename__] = [deepcopy({c.name: getattr(row, c.name) for c in model.__table__.columns})
                                      for row in rows]
    return result


async def day_plan(s, eid, scene, start, end):
    plan = good(await s.client.post('/api/v1/attendance/settings/day-policies', json=dict(
        DEFAULTS, name='合成跨月明确排班日', scenario=scene, method='schedule_day',
        scope_type='employee', scope_values=[eid], effective_from=str(start), effective_to=str(end))), 201)
    event = good(await s.client.post(f"/api/v1/attendance/settings/day-policies/{plan['id']}/enabled",
        json=dict(expected_digest=plan['digest'], expected_event_id=0)))
    return plan, event['event_id']


@pytest.mark.asyncio
async def test_cross_month_public_exempt_leave_and_single_cards_only_count_proved_union(preview_sample):
    await arrange_public_exempt_leave(preview_sample, START, END)


async def arrange_public_exempt_leave(s, start, end):
    eid = s.people[0].id
    shift_id = await s.db.scalar(select(ShiftSchedule.shift_id).where(
        ShiftSchedule.employee_id == eid, ShiftSchedule.work_date == date(2026, 11, 2)))
    # 预留明确邻日排班，避免把缺邻班造成的“待核对”误当作分钟合并错误。
    s.db.add_all([ShiftSchedule(employee_id=eid, work_date=day, shift_id=shift_id)
                 for day in [start - timedelta(days=1), start, end, end + timedelta(days=1)]])
    s.db.add_all([
        PunchRecord(employee_id=eid, work_date=start, punch_type='punch_out', punch_minute=1080,
            source_system='csv', external_id=s.prefix+'cross-month-out-only', content_hash='c' * 64),
        PunchRecord(employee_id=eid, work_date=end, punch_type='punch_in', punch_minute=540,
            source_system='csv', external_id=s.prefix+'cross-month-in-only', content_hash='c' * 64),
    ])
    source = await s.db.get(OutingRule, s.preview_body['source_id'])
    source.punch_required = False
    source.count_rest_days = False
    exemption = AttendanceExempt(target_type='employee', target_id=eid,
        reason='合成仅豁免已选假别，不豁免打卡', no_punch_display=False)
    s.db.add(exemption)
    await s.db.commit()

    # 使用可信申请与真实批准，不直接拼装已批准的业务记录。
    await s.approved(date=str(start), start_time='09:00', end_time='10:00')
    await s.approved('leave', start_date=str(start), end_date=str(start),
        start_time='09:30', end_time='10:30', days='.125')
    await s.approved(date=str(end), start_time='10:00', end_time='11:00')
    await s.approved('leave', start_date=str(end), end_date=str(end),
        start_time='10:30', end_time='11:30', days='.125')

    reviewed = good(await s.client.post('/api/v1/attendance/public-outing-rule-versions', json=dict(
        source_id=source.id, expected_digest=reviews.digest(reviews.snapshot(source)), employee_ids=[eid],
        effective_from=str(start), effective_to=str(end))), 201)
    outing_day, outing_event = await day_plan(s, eid, 'outing', start, end)
    public_version = good(await s.client.post('/api/v1/attendance/public-attendance', json=dict(
        name='合成跨月公出出勤', replaces_id=None, outing=dict(rule_id=reviewed['id'],
            expected_rule_digest=reviewed['digest'], day_id=outing_day['id'],
            expected_day_digest=outing_day['digest'], event_id=outing_event), trip=None,
        employee_ids=[eid], start_date=str(start), end_date=str(end))), 201)
    good(await s.client.post(f"/api/v1/attendance/public-attendance/{public_version['id']}/actions", json=dict(
        checksum=public_version['digest'], expected_event_id=public_version['last_event_id'],
        action='enabled', reason='核对跨月可信公出')))

    source_view = good(await s.client.get(f'/api/v1/attendance/exempt-review-versions/sources/{exemption.id}'))
    exempt_review = good(await s.client.post('/api/v1/attendance/exempt-review-versions', json=dict(
        source_id=exemption.id, expected_digest=source_view['digest'], employee_ids=[eid],
        effective_from=str(start), effective_to=str(end), policy=dict(
            punch_exempt=False, leave_type_keys=['personal'], expected_catalog_digest=source_view['catalog_digest']))), 201)
    assert exempt_review['attendance_policy']['punch_exempt'] is False
    assert exempt_review['attendance_policy']['leave_type_keys'] == ['personal']
    exempt_day, exempt_event = await day_plan(s, eid, 'exempt', start, end)
    exempt_version = good(await s.client.post('/api/v1/attendance/exempt-execution', json=dict(
        name='合成跨月仅假别豁免', replaces_id=None, rule_version_id=exempt_review['id'],
        expected_rule_digest=exempt_review['digest'], day_version_id=exempt_day['id'],
        expected_day_digest=exempt_day['digest'], day_event_id=exempt_event,
        employee_ids=[eid], start_date=str(start), end_date=str(end))), 201)
    good(await s.client.post(f"/api/v1/attendance/exempt-execution/{exempt_version['id']}/actions", json=dict(
        checksum=exempt_version['digest'], expected_event_id=exempt_version['last_event_id'],
        action='enabled', reason='只豁免所选假别的考勤扣减')))

    before = await unchanged_business(s)
    for _ in range(2):
        good(await s.client.post('/api/v1/attendance/calculate', json=dict(
            employee_ids=[eid], start_date=str(start), end_date=str(end), use_schedule=True)))
        days = (await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == eid,
            DailyAttendance.work_date.between(start, end)).order_by(DailyAttendance.work_date)
            .execution_options(populate_existing=True))).all()
        assert [row.work_date for row in days] == [start, end]
        for row in days:
            assert row.actual_minutes == 0 and row.leave_minutes == 60 and row.is_missing_punch
            assert not invalid(row)
            value = row.public_result
            assert value['standard_minutes'] == 480 and value['actual_minutes'] == 90
            assert value['unproved_minutes'] == 390 and value['leave_minutes'] == 0
            assert value['is_missing_punch'] and not value['is_absent'] and not value['is_full_attendance']
            coverage = row.public_basis['day']['coverage']
            assert coverage['public_minutes'] == 30 and coverage['exempt_leave_minutes'] == 60
            assert coverage['punch_minutes'] == coverage['deducted_leave_minutes'] == 0
            assert value['actual_minutes'] + value['unproved_minutes'] == value['standard_minutes']
            assert row.exempt_result['actual_minutes'] == 60
        assert await unchanged_business(s) == before

    # 员工端按两个自然月分别读取，仍采用同一份合并结果而非仅豁免的60分钟。
    for day in [start, end]:
        own = good(await s.client.get('/api/v1/my/attendance/summary', params=dict(period=day.strftime('%Y-%m'))))
        item = next(row for row in own['days'] if row['work_date'] == str(day))
        assert item['actual_minutes'] == 0 and item['attendance_result']['actual_minutes'] == 90
        assert item['attendance_result']['is_missing_punch']
    assert await unchanged_business(s) == before
