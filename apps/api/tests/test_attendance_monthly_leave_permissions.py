"""考勤月报汇总和假别权限在隔离测试库中分别核对。"""
from copy import deepcopy

import pytest
from sqlalchemy import select

from app.models.attendance import AttendanceMonthSummary, LeaveRecord
from tests.test_attendance_closing_execution import basis, day, expanded, final_lock, good, locks, sample  # noqa: F401
from tests.test_attendance_core_read_roles import login_reader
from tests.test_attendance_waiting_access import PERIOD, attendance_writer, snapshot, training_writer  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401

PATH = '/api/v1/attendance/monthly-report'


async def read_report(client, period, employee_id):
    result = good(await client.get(PATH, params={'period': period}))
    return next(row for row in result['items'] if row['employee_id'] == employee_id)


@pytest.mark.asyncio
async def test_stored_monthly_summary_retains_attendance_without_leave_read(attendance_writer):
    s = attendance_writer
    # 使用该用例独有的月报，预置非空的历史假别分布。
    async with s.factory.begin() as db:
        summary = await db.scalar(select(AttendanceMonthSummary).where(
            AttendanceMonthSummary.employee_id == s.attendance_target,
            AttendanceMonthSummary.period == PERIOD,
        ))
        assert summary is not None
        summary.leave_days_by_type = '{"personal": 0.5}'
    before = await snapshot(s)

    attendance_reader = await login_reader(s, ['attendance:read'])
    restricted = await read_report(attendance_reader, PERIOD, s.attendance_target)
    assert restricted['actual_days'] == 1
    assert restricted['stored_summary_available'] and not restricted['uses_daily_closing']
    assert not restricted['needs_refresh']
    assert 'leave_days_by_type' not in restricted and 'leave_type_labels' not in restricted

    both_reader = await login_reader(s, ['attendance:read', 'leave:read'])
    full = await read_report(both_reader, PERIOD, s.attendance_target)
    assert full.pop('leave_days_by_type') == {'personal': 0.5}
    assert full.pop('leave_type_labels') == {'personal': '事假'}
    assert full == restricted
    assert await snapshot(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('stored', [True, False])
async def test_closed_month_masks_leave_breakdown_without_altering_summary_or_lock(final_lock, stored):
    s = final_lock
    period = '2026-10'
    # 请假与核定日分开。核定仍只确认 21 日缺卡，其余日期照常汇总。
    leave_id = good(await s.leave('2026-10-26'), 201)['id']
    good(await s.recalc('2026-10-26', '2026-10-26'))
    if stored:
        good(await s.client.post(PATH + '/generate', params={'period': period}, json={}))
    good(await s.close(), 201)

    query = select(AttendanceMonthSummary).where(
        AttendanceMonthSummary.employee_id == s.eid, AttendanceMonthSummary.period == period
    ).execution_options(populate_existing=True)
    summary = await s.db.scalar(query)
    assert (summary is not None) is stored
    before_summary = deepcopy(summary.leave_days_by_type) if summary is not None else None
    before_closing = deepcopy((await day(s)).closing_basis)

    s.set_scope('company', permissions=frozenset({'attendance:read'}))
    restricted = await read_report(s.client, period, s.eid)
    assert restricted['uses_daily_closing'] and not restricted['needs_refresh']
    assert restricted['stored_summary_available'] is stored
    result = restricted['attendance_result']
    assert result['processing_kind'] == 'closing' and result['confirmed_absent_minutes'] == 480
    assert 'leave_days_by_type' not in restricted and 'leave_days_by_type' not in result

    s.set_scope('company', permissions=frozenset({'attendance:read', 'leave:read'}))
    full = await read_report(s.client, period, s.eid)
    assert full.pop('leave_days_by_type') == ({'personal': 1} if stored else {})
    assert full['attendance_result'].pop('leave_days_by_type') == {'personal': 1}
    assert full.pop('leave_type_labels') == {'personal': '事假'}
    assert full == restricted
    summary = await s.db.scalar(query)
    assert (summary is not None) is stored
    assert (summary.leave_days_by_type if summary is not None else None) == before_summary
    assert (await day(s)).closing_basis == before_closing
    assert (await s.db.get(LeaveRecord, leave_id, populate_existing=True)).status == 'approved'


@pytest.mark.asyncio
async def test_custom_leave_name_only_follows_visible_approval_steps(attendance_writer):
    from app.models.attendance import LeaveType
    from app.services.approval_step_fields import project_step_row
    from app.services.leave_labels import attach_approval_leave_labels
    from app.services.permissions import Principal

    s = attendance_writer
    principal = Principal(user_id=1, username="review-test", employee_id=None, is_super=True)
    async with s.factory() as db:
        db.add(LeaveType(key="test_care_label", name="演示家庭照护假"))
        await db.flush()
        row = {"business_type": "leave", "form": {"leave_type": "test_care_label"}}
        hidden = project_step_row(row, {"field_access": {"leave_type": {"mode": "hidden"}}}, principal)
        shown = project_step_row(row, {"field_access": {"leave_type": {"mode": "readonly"}}}, principal)
        masked = {"business_type": "leave", "form": {"leave_type": "***"}}
        managed = {"business_type": "leave", "form": {}, "pending_nodes": [hidden, shown]}
        await attach_approval_leave_labels(db, [managed, masked])
        assert "leave_type_label" not in hidden and "leave_type_label" not in masked
        assert "leave_type_label" not in managed and hidden["form"] == {}
        assert shown["leave_type_label"] == "演示家庭照护假"
        assert shown["form"] == row["form"] and "leave_type_label" not in row
        await db.rollback()
