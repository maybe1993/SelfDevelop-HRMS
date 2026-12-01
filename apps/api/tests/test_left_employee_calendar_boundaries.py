"""服务器真实工资样本的任职日期边界；既有离职反例保持原样。"""
from copy import deepcopy
from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.core.employment_dates import employment_day
from app.models.attendance import (
    AttendanceChange, AttendanceMonthSummary, DailyAttendance, PunchRecord, ShiftSchedule,
)
from app.models.hr import LifecycleEvent, PersonnelProfile
from app.models.system import Employee
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_left_employee_historical_recalculation import (
    historical_employee, DAY, daily, post_ok, protected,
)


async def daily_snapshot(s):
    async with s.factory() as db:
        rows = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id.in_([s.eid, s.left_history_sentinel]))
            .order_by(DailyAttendance.id))).all()
        return [deepcopy({c.name: getattr(row, c.name)
                          for c in DailyAttendance.__table__.columns}) for row in rows]


async def resign(s, day='2026-12-01'):
    result = await post_ok(s, f'/api/v1/hr/employees/{s.eid}/lifecycle', dict(
        action='resign', effective_date=day, last_pay_date=day, reason=s.left_history_prefix))
    assert result['status_after'] == 'left'


async def recalculate(s, start='2026-12-01', end='2026-12-01', extra_ids=()):
    return await s.a.post('/api/v1/attendance/calculate', json=dict(
        employee_ids=[s.eid, s.left_history_sentinel, *extra_ids],
        start_date=start, end_date=end))


@pytest_asyncio.fixture
async def last_day_hire(historical_employee):
    s = historical_employee
    employee_id = None
    prefix = s.left_history_prefix + '-NEW'
    try:
        created = await post_ok(s, '/api/v1/hr/employees', dict(
            employee_no=prefix, name='上海日期月末入职对照', hire_date='2026-12-31'), 201)
        employee_id = created['id']
        detail = await s.a.get(f'/api/v1/hr/employees/{employee_id}')
        assert detail.status_code == 200, detail.text
        assert detail.json()['hire_date'] == '2026-12-31'
        async with s.factory() as db:
            employee = await db.get(Employee, employee_id)
            # 核对业务日，不假设日期接口保存后必定变成UTC前一天。
            assert employment_day(employee.hire_date) == date(2026, 12, 31)
            shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(
                ShiftSchedule.employee_id == s.eid).limit(1))
        await post_ok(s, '/api/v1/attendance/schedule/assign', dict(items=[dict(
            employee_id=employee_id, work_date='2026-12-31', shift_id=shift_id)]))
        imported = await post_ok(s, '/api/v1/attendance/import/punches', dict(
            source_system=s.left_history_prefix, client_batch_no=prefix,
            mapping_version='v1', records=[dict(external_id=prefix + '-' + side,
                employee_no=prefix, work_date='2026-12-31', punch_type=side, punch_minute=clock)
                for side, clock in [('punch_in', '09:00'), ('punch_out', '18:00')]]))
        assert imported['success_rows'] == 2
        yield s, employee_id
    finally:
        if employee_id is not None:
            async with s.factory() as db:
                for model in (AttendanceMonthSummary, AttendanceChange, DailyAttendance,
                              ShiftSchedule, PunchRecord, LifecycleEvent, PersonnelProfile):
                    await db.execute(delete(model).where(model.employee_id == employee_id))
                await db.execute(delete(Employee).where(Employee.id == employee_id))
                await db.commit()


@pytest.mark.asyncio
async def test_whole_month_only_recalculates_actual_employment_days_and_preserves_locked_person(last_day_hire):
    s, newcomer = last_day_hire
    await resign(s)
    before = await protected(s)
    response = await recalculate(s, end='2026-12-31', extra_ids=[newcomer])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['computed_days'] == result['scheduled_employees_days'] == 2
    assert [row['employee_id'] for row in result['skipped_locked_employees']] == [s.left_history_sentinel]
    assert (await daily(s, s.eid))['actual_minutes'] == 480
    async with s.factory() as db:
        december = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id.in_([s.eid, newcomer]),
            DailyAttendance.work_date.between(date(2026, 12, 1), date(2026, 12, 31)))
            .order_by(DailyAttendance.employee_id, DailyAttendance.work_date))).all()
        assert {(row.employee_id, row.work_date) for row in december} == {
            (s.eid, DAY), (newcomer, date(2026, 12, 31))}
        assert all(row.actual_minutes == row.standard_minutes == 480 for row in december)
    assert await protected(s) == before
    print({'proof': 'EMPLOYMENT_MONTH_CLIPPED', 'computed_days': 2,
           'new_hire_days': 1, 'left_employee_days': 1,
           'outside_employment_rows': 0, 'locked_person_and_old_wages_unchanged': True})


@pytest.mark.asyncio
async def test_unknown_or_reversed_left_dates_refuse_whole_batch_without_writing(historical_employee):
    s = historical_employee
    await resign(s)
    async with s.factory() as db:
        person = await db.get(Employee, s.eid)
        original = (person.hire_date, person.leave_date)
    try:
        # 模拟旧资料缺失或损坏；不伪造任何审批或工资依据。
        for hire, leave in [(None, original[1]), (original[0], None),
                            (original[1], original[0])]:
            async with s.factory() as db:
                person = await db.get(Employee, s.eid)
                person.hire_date, person.leave_date = hire, leave
                await db.commit()
            before, days = await protected(s), await daily_snapshot(s)
            response = await recalculate(s)
            assert response.status_code == 404, response.text
            assert '日期' in response.json()['message'] and '本次整批未重算' in response.json()['message']
            assert await protected(s) == before and await daily_snapshot(s) == days
    finally:
        async with s.factory() as db:
            person = await db.get(Employee, s.eid)
            person.hire_date, person.leave_date = original
            await db.commit()


@pytest.mark.asyncio
async def test_missing_in_service_schedule_refuses_all_other_unlocked_changes(last_day_hire):
    s, newcomer = last_day_hire
    # 离职日当天仍属于在职范围；缺这一天排班不能借离职状态跳过。
    await resign(s, '2026-12-02')
    before, days = await protected(s), await daily_snapshot(s)
    response = await recalculate(s, end='2026-12-31', extra_ids=[newcomer])
    assert response.status_code == 404, response.text
    assert '2026-12-02' in response.json()['message'] and '本次未重算' in response.json()['message']
    assert await protected(s) == before and await daily_snapshot(s) == days
    async with s.factory() as db:
        assert await db.scalar(select(DailyAttendance.id).where(
            DailyAttendance.employee_id == newcomer)) is None
