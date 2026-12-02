"""考勤和审批模板的日常办理。逐项核对成功状态、实际保存结果和角色。"""
from copy import deepcopy

import pytest

from tests import test_attendance_settings_shift_waiting_access as shifts
from tests import test_attendance_waiting_access as attendance
from tests import test_day_period_waiting_access as periods
from tests import test_flow_management_waiting_access as templates
from tests import test_leave_management_waiting_access as leave
from tests import test_overtime_rules_waiting_access as overtime
from tests import test_remaining_attendance_settings_waiting_access as settings
from tests.test_normal_role_business_actions import confirm_actor, record
from tests.test_attendance_settings_shift_waiting_access import settings_shift_writer
from tests.test_attendance_waiting_access import attendance_writer
from tests.test_day_period_waiting_access import accounts, day_period_writer, payroll_transactions
from tests.test_flow_management_waiting_access import flow_writer
from tests.test_leave_management_waiting_access import leave_manager
from tests.test_overtime_rules_waiting_access import overtime_writer
from tests.test_remaining_attendance_settings_waiting_access import remaining_settings_writer
from tests.test_training_write_access import training_writer


async def save(actor, command, state):
    method, path, payload, expected = command
    company = await confirm_actor(actor)
    before = await state()
    response = await actor.request(method, path, json=payload)
    assert response.status_code == expected, response.text
    return company, response, before, await state()


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', sorted({name for name, _ in settings.SCENARIOS}))
async def test_attendance_preferences(remaining_settings_writer, operation):
    s = remaining_settings_writer
    _, _, method, path, payload, status = settings.remaining_settings_operation(s, operation)
    company, response, before, after = await save(s.worker, (method, path, payload, status),
                                                  lambda: settings.remaining_settings_state(s))
    settings.assert_remaining_normal(s, operation, payload, response, before, after)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', sorted({name for name, _, _ in shifts.CASES}))
async def test_shift_and_schedule_preferences(settings_shift_writer, operation):
    s = settings_shift_writer
    _, _, method, path, payload, status = await shifts.settings_operation(s, operation)
    company, response, before, after = await save(s.worker, (method, path, payload, status),
                                                  lambda: shifts.settings_shift_state(s))
    shifts.assert_settings_normal_effect(s, operation, payload, response, before, after)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', sorted({name for name, _ in attendance.CASES}))
async def test_schedule_day_and_month(attendance_writer, operation):
    s = attendance_writer
    current = await attendance.snapshot(s)
    s.attendance_current_daily = deepcopy(attendance.target_row(current, 'daily_attendance', s))
    s.attendance_current_month = deepcopy(attendance.target_row(current, 'attendance_month_summary', s))
    assert s.attendance_current_daily['actual_minutes'] == 480
    assert s.attendance_current_month['actual_days'] == 1
    await attendance.prepare_operation(s, operation)
    method, path, payload = attendance.command(s, operation)
    company, response, before, after = await save(s.attendance_worker, (method, path, payload, 200),
                                                  lambda: attendance.snapshot(s))
    attendance.assert_normal(s, operation, response, before, after)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', periods.OPERATIONS)
async def test_calendar_and_periods(day_period_writer, operation):
    s = day_period_writer
    await periods.prepare_day_period_operation(s, operation)
    path, payload, status = periods.day_period_command(s, operation)
    company, response, before, after = await save(s.dp_worker, ('POST', path, payload, status),
                                                  lambda: periods.day_period_state(s))
    periods.normal_day_period_effect(s, operation, response, before, after)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', leave.OPERATIONS)
async def test_leave_settings_and_records(leave_manager, operation):
    s = leave_manager
    command = await leave.leave_operation(s, operation)
    company, response, before, after = await save(s.worker, command, lambda: leave.leave_state(s))
    leave.normal_effect(s, operation, command[2], response, before, after)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', overtime.MANAGER)
async def test_overtime_plan_versions(overtime_writer, operation):
    s = overtime_writer
    await overtime.prepare(s, operation)
    method, path, payload, _, _, _ = await overtime.request_case(s, operation)
    status = 201 if operation in ('version_create', 'cap_create') else 200
    company, response, before, after = await save(s.ot_worker, (method, path, payload, status),
                                                  lambda: overtime.state(s))
    await overtime.normal(s, operation, payload, response, before, after)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', templates.OPERATIONS)
async def test_approval_template_maintenance(flow_writer, operation):
    s = flow_writer
    _, _, method, path, payload, status = await templates.prepare_operation(s, operation)
    company, response, before, after = await save(s.worker, (method, path, payload, status),
                                                  lambda: templates.flow_state(s))
    templates.assert_normal_effect(s, operation, payload, response, before, after)
    record(operation, response, company)
