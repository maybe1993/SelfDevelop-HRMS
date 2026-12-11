"""个人宽限变更隔离于同一公出方案的其他日报及锁定资料。"""
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json

import pytest
from sqlalchemy import select

from app.api.deps import get_current_principal
from app.main import app
from app.models.attendance import OutingRule, PunchRecord, ShiftSchedule
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.system import Role, UserRole
from app.services import public_outing_versions
from app.services.attendance_freshness import snapshot, status
from app.services.attendance_inputs import signatures
from app.services.day_policy_rules import DEFAULTS
from app.services.payroll_inputs import aggregate_attendance
from tests.portal_cookie_fixtures import login_existing_portal_user
from tests.test_approval_completion import completion  # noqa: F401
from tests.test_hs01_scope import sample  # noqa: F401
from tests.test_public_attendance_execution import good
from tests.test_public_outing_preview import preview_sample, public  # noqa: F401
from tests.test_request_contract import requests_sample  # noqa: F401


FIRST = date(2026, 11, 2)
LAST = date(2026, 11, 3)
DAY_RANGE = {'start_date': str(FIRST), 'end_date': str(LAST)}
ATTENDANCE_API = '/api/v1/attendance'
LOCKS = f'{ATTENDANCE_API}/settings/period-locks'
PUBLIC = f'{ATTENDANCE_API}/public-attendance'
RULES = f'{ATTENDANCE_API}/settings/punch-tolerances'


async def enable_shared_public_attendance(s, employees):
    source = await s.db.get(OutingRule, s.preview_body['source_id'])
    source.punch_required = False
    source.scope_values = json.dumps(employees)
    await s.db.flush()

    review = good(await s.client.post(f'{ATTENDANCE_API}/public-outing-rule-versions', json={
        'source_id': source.id,
        'expected_digest': public_outing_versions.digest(public_outing_versions.snapshot(source)),
        'employee_ids': employees, 'effective_from': str(FIRST), 'effective_to': str(LAST),
    }), 201)
    day_plan = good(await s.client.post(f'{ATTENDANCE_API}/settings/day-policies', json={
        **DEFAULTS, 'name': '两位员工公出归属', 'scenario': 'outing', 'method': 'schedule_day',
        'scope_type': 'employee', 'scope_values': employees,
        'effective_from': str(FIRST), 'effective_to': str(LAST),
    }), 201)
    day_event = good(await s.client.post(f"{ATTENDANCE_API}/settings/day-policies/{day_plan['id']}/enabled",
        json={'expected_digest': day_plan['digest'], 'expected_event_id': 0}))
    plan = good(await s.client.post(PUBLIC, json={
        **DAY_RANGE, 'name': '两人两日公出出勤', 'employee_ids': employees,
        'outing': {
            'rule_id': review['id'], 'expected_rule_digest': review['digest'],
            'day_id': day_plan['id'], 'expected_day_digest': day_plan['digest'], 'event_id': day_event['event_id'],
        },
    }), 201)
    enabled = good(await s.client.post(f"{PUBLIC}/{plan['id']}/actions", json={
        'checksum': plan['digest'], 'expected_event_id': plan['last_event_id'],
        'action': 'enabled', 'reason': '核对共用公出方案',
    }))
    assert enabled['state'] == 'enabled' and enabled['employee_ids'] == employees
    return plan['id']


@pytest.mark.asyncio
async def test_personal_tolerance_leaves_colleagues_public_attendance_and_locked_payroll_readable(preview_sample):
    s = preview_sample
    first_employee, locked_employee = [person.id for person in s.people[:2]]
    employees = [first_employee, locked_employee]
    shift_id = await s.db.scalar(select(ShiftSchedule.shift_id).where(
        ShiftSchedule.employee_id == first_employee, ShiftSchedule.work_date == FIRST))
    s.db.add_all([
        ShiftSchedule(employee_id=locked_employee, work_date=day, shift_id=shift_id)
        for day in (FIRST, LAST)
    ])
    for employee in employees:
        for day in (FIRST, LAST):
            for side, minute in (('punch_in', 545), ('punch_out', 1080)):
                external_id = f'{s.prefix}-{employee}-{day}-{side}'
                s.db.add(PunchRecord(employee_id=employee, work_date=day, punch_type=side,
                    punch_minute=minute, source_system='csv', external_id=external_id,
                    content_hash=sha256(external_id.encode()).hexdigest()))

    # 使用原夹具的隔离事务与账号，实际给账号分配角色并重新登录。
    role = Role(code=f'{s.prefix}-attendance-admin', name='隔离考勤管理员', is_super=True)
    s.db.add(role)
    await s.db.flush()
    s.db.add(UserRole(user_id=s.actor, role_id=role.id))
    app.dependency_overrides.pop(get_current_principal)
    await login_existing_portal_user(s, s.user, actor_id=s.actor, employee_id=first_employee)
    assert good(await s.client.get('/api/v1/auth/me'))['is_super'] is True

    plan_id = await enable_shared_public_attendance(s, employees)
    recalc = f'{ATTENDANCE_API}/calculate'
    records = f'{ATTENDANCE_API}/records'

    async def read_days():
        response = good(await s.client.get(records, params=DAY_RANGE))
        return {(r['employee_id'], date.fromisoformat(r['work_date'])): r for r in response['items']}

    assert good(await s.client.post(recalc, json={**DAY_RANGE, 'employee_ids': employees,
                                                  'use_schedule': True}))['computed_days'] == 4
    initial_days = await read_days()
    assert set(initial_days) == {(employee, day) for employee in employees for day in (FIRST, LAST)}
    assert all(row['attendance_result']['processing_kind'] == 'public'
               and row['actual_late_minutes'] == 5 and row['late_abnormal'] for row in initial_days.values())

    lock_range = {**DAY_RANGE, 'employee_ids': [locked_employee]}
    preview = good(await s.client.post(f'{LOCKS}/preview', json=lock_range))
    assert preview['complete'], preview['rows']
    locked = good(await s.client.post(LOCKS, json={
        **lock_range, 'name': '仅锁定乙的两天考勤', 'reason': '核对共用方案下的独立锁定',
        'preview_token': preview['preview_token'],
    }), 201)
    assert locked['state'] == 'locked' and locked['closing_confirmed']
    saved_days = await read_days()
    saved_locked_days = {key: row for key, row in saved_days.items() if key[0] == locked_employee}
    assert len(saved_locked_days) == 2
    assert all(row['attendance_result']['processing_kind'] == 'closing'
               and not row['needs_recalculation'] for row in saved_locked_days.values())

    locked_snapshot = await snapshot(s.db, locked_employee, FIRST, LAST)
    assert locked_snapshot['closing_attendance']['days'] == 2
    locked_rows, pending = await status(s.db, [locked_employee], FIRST, LAST)
    assert not pending
    locked_inputs = aggregate_attendance(locked_rows)
    # 复用既有隔离薪资方案，写入已锁工资样本，并通过正式工资详情接口读回。
    task = PayrollTask(period='2026-11', scheme_id=s.scheme.id, status='locked',
                       idempotency_key=f'{s.prefix}-shared-public-locked')
    s.db.add(task)
    await s.db.flush()
    payroll = PayrollDetail(task_id=task.id, employee_id=locked_employee, period=task.period, status='locked',
        gross_pay=Decimal('3100.01'), net_pay=Decimal('3090.00'), tax=Decimal('10.01'),
        attendance_snapshot=locked_snapshot)
    s.db.add(payroll)
    await s.db.flush()
    wage_path = f'/api/v1/payroll/details/{payroll.id}'
    before_wage = good(await s.client.get(wage_path))
    assert before_wage['status'] == 'locked' and Decimal(before_wage['net_pay']) == Decimal('3090.00')
    assert before_wage['attendance_explanation']['processing_kind'] == 'closing'

    baseline, _ = await signatures(s.db, employees, FIRST, LAST)
    baseline_rows, pending = await status(s.db, employees, FIRST, LAST)
    assert not pending
    assert {(r.employee_id, r.work_date): r.input_signature for r in baseline_rows} == baseline
    draft = good(await s.client.post(RULES, json={
        'name': '仅甲首日的五分钟宽限', 'employee_ids': [first_employee],
        'start_date': str(FIRST), 'end_date': str(FIRST), 'late_tolerance': 5, 'early_tolerance': 5,
    }), 201)
    assert draft['status'] == 'draft'

    target = (first_employee, FIRST)
    for action, expected_status, abnormal in (('activate', 'active', False), ('deactivate', 'inactive', True)):
        changed = good(await s.client.post(f'{RULES}/{draft["id"]}/{action}',
                                           json={'reason': '核对甲的单日宽限'}))
        assert changed['status'] == expected_status
        current, _ = await signatures(s.db, employees, FIRST, LAST)
        assert {key for key in baseline if current[key] != baseline[key]} == ({target} if action == 'activate' else set())
        old_rows, pending = await status(s.db, employees, FIRST, LAST)
        assert set(pending) == {target}
        assert all(row.input_signature == baseline[row.employee_id, row.work_date]
                   for row in old_rows if (row.employee_id, row.work_date) != target)

        refreshed = good(await s.client.post(recalc, json={**DAY_RANGE, 'employee_ids': employees, 'use_schedule': True}))
        assert refreshed['computed_days'] == 2
        assert [item['employee_id'] for item in refreshed['skipped_locked_employees']] == [locked_employee]
        current_days = await read_days()
        assert current_days[target]['actual_late_minutes'] == 5
        assert current_days[target]['late_abnormal'] is abnormal
        assert current_days[target]['attendance_result']['processing_kind'] == 'public'
        assert {key: row for key, row in current_days.items() if key[0] == locked_employee} == saved_locked_days

        checked_rows, pending = await status(s.db, employees, FIRST, LAST)
        assert not pending
        assert {(r.employee_id, r.work_date): r.input_signature for r in checked_rows} == current
        assert all(row.public_basis['execution_version_id'] == plan_id for row in checked_rows)
        assert await snapshot(s.db, locked_employee, FIRST, LAST) == locked_snapshot
        assert aggregate_attendance([r for r in checked_rows if r.employee_id == locked_employee]) == locked_inputs
        assert next(row for row in good(await s.client.get(LOCKS)) if row['id'] == locked['id']) == locked
        assert good(await s.client.get(wage_path)) == before_wage
