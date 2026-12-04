"""实际办理入口。使用独立演示资料、已授权角色及业务记录逐项核对。"""
from datetime import date, datetime
import json

from zoneinfo import ZoneInfo

import pytest
from starlette.routing import Match

from app.main import app
from tests import test_last_thirteen_settings_waiting_access as settings
from tests import test_org_hr_remaining_waiting_access as personnel
from tests import test_payroll_remaining_waiting_access as wages
from tests import test_public_named_versions_waiting_access as public
from tests import test_schedule_named_versions_waiting_access as schedules
from tests import test_training_insurance_remaining_waiting_access as training
from tests.named_version_waiting_helpers import (
    accounts, day_period_writer, named_version_state, named_version_writer, payroll_transactions,
)
from tests.test_last_thirteen_settings_waiting_access import last_settings_writer
from tests.test_org_hr_remaining_waiting_access import org_hr_writer
from tests.test_payroll_remaining_waiting_access import payroll_writer
from tests.test_public_named_versions_waiting_access import public_named_writer
from tests.test_schedule_named_versions_waiting_access import schedule_named_writer
from tests.test_training_insurance_remaining_waiting_access import remaining_writer
from tests.test_training_write_access import training_writer


async def confirm_actor(client):
    me = await client.get('/api/v1/auth/me')
    assert me.status_code == 200 and client.cookies.get('session_id')
    member = me.json()
    assert member['is_super'] is False and member['roles']
    return member['data_scope_unrestricted']


def record(operation, response, company):
    request = response.request
    scope = {'type': 'http', 'method': request.method, 'path': request.url.path, 'root_path': ''}
    path = next(route.path for route in app.routes if route.matches(scope)[0] == Match.FULL)
    print('NORMAL_ROLE_OPERATION ' + json.dumps(
        {'operation': operation, 'method': request.method, 'path': path, 'status': response.status_code,
         'regular_role': True, 'company_scope': company}, sort_keys=True))


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', personnel.OPERATIONS)
async def test_personnel_and_contract_authorized_saves(org_hr_writer, operation):
    s = org_hr_writer
    company = await confirm_actor(s.org_hr_worker)
    method, path, payload, _, _ = personnel.request_case(s, operation)
    before = await personnel.records(s)
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    response = await s.org_hr_worker.request(method, path, json=payload)
    created = operation in {'department_create', 'position_create', 'employee_create', 'contract_create', 'contract_renew'}
    assert response.status_code == (201 if created else 200), response.text
    personnel.assert_normal_save(s, operation, payload, before, await personnel.records(s), today)
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', training.OPERATIONS)
async def test_training_and_insurance_authorized_saves(remaining_writer, operation):
    s = remaining_writer
    actor = await training.insurance_operator(s) if operation.startswith('insurance_') else s.worker
    company = await confirm_actor(actor)
    _, _, method, path, payload, status = training.operation_request(s, operation)
    before = await training.remaining_state(s)
    response = await actor.request(method, path, json=payload)
    assert response.status_code == status, response.text
    training.assert_normal_change(s, operation, payload, response, before, await training.remaining_state(s))
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', settings.OPERATIONS)
async def test_attendance_settings_authorized_saves(last_settings_writer, operation):
    s = last_settings_writer
    company = await confirm_actor(s.worker)
    status = settings.last_operation(s, operation)[-1]
    before = await settings.last_state(s)
    response = await settings.last_request(s, s.worker, operation)
    assert response.status_code == status, response.text
    settings.last_normal_effect(s, operation, response, before, await settings.last_state(s))
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', [name for name, condition in
    wages.SCHEME_CASES + wages.ISSUE_CASES + wages.ACK_CASES if condition == 'none'])
async def test_wage_plan_and_payslip_authorized_saves(payroll_writer, operation):
    s = payroll_writer
    await wages.prepare(s, operation)
    company = await confirm_actor(s.payroll_worker)
    method, path, payload, status = wages.command(s, operation)
    before = await wages.snapshot(s)
    response = await s.payroll_worker.request(method, path, json=payload)
    assert response.status_code == status, response.text
    wages.assert_normal(s, operation, response, before, await wages.snapshot(s))
    record(operation, response, company)


async def save_version(s, operation, command, check):
    company = await confirm_actor(s.dp_worker)
    path, payload, status = command
    before = await named_version_state(s)
    response = await s.dp_worker.post(path, json=payload)
    assert response.status_code == status, response.text
    check(s, operation, response, before, await named_version_state(s))
    record(operation, response, company)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', schedules.OPERATIONS)
async def test_schedule_versions_authorized_saves(schedule_named_writer, operation):
    s = schedule_named_writer
    command = await schedules.schedule_version_command(s, operation)
    await save_version(s, operation, command, schedules.schedule_named_normal_effect)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', public.OPERATIONS)
async def test_public_attendance_versions_authorized_saves(public_named_writer, operation):
    s = public_named_writer
    command, _ = await public.public_named_command(s, operation)
    await save_version(s, operation, command, public.public_named_normal_effect)
