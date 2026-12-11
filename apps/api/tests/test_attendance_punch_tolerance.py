"""用正式登录接口核对员工宽限规则的范围、边界和期间保护。"""
import asyncio
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.attendance_punch_tolerance import (
    AttendancePunchTolerance as Rule,
    AttendancePunchToleranceEmployee as Member,
)
from app.models.payroll import PayrollDetail, PayrollTask, SalaryScheme
from app.services.attendance_freshness import lock_sources
from app.services.attendance_locks import stage_lock
from app.services.attendance_punch_tolerance import load_active_tolerances
from tests.rbac_client import patch_role
from tests.test_remaining_attendance_settings_waiting_access import accounts, remaining_settings_writer  # noqa: F401


BASE = '/api/v1/attendance/settings/punch-tolerances'
FIRST = date(2027, 3, 31)
LAST = date(2027, 4, 2)
PERMISSIONS = ['attendance:read', 'attendance:write', 'attendance:calculate']


@pytest_asyncio.fixture
async def tolerance_settings(remaining_settings_writer):
    s = remaining_settings_writer
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            rule_ids = list(await db.scalars(select(Member.rule_id).where(Member.employee_id.in_(s.rs_people))))
            await db.execute(delete(Member).where(Member.rule_id.in_(rule_ids)))
            await db.execute(delete(Rule).where(Rule.id.in_(rule_ids)))


async def login_role(s, scope='dept', permissions=PERMISSIONS):
    changed = await patch_role(s.admin, s.rid, dict(data_scope_type=scope, permission_codes=permissions))
    assert changed.status_code == 200, changed.text
    client, response = await s.login()
    assert response.status_code == 200 and client.cookies.get('session_id')
    me = await client.get('/api/v1/auth/me')
    assert me.status_code == 200 and me.json()['is_super'] is False
    return client


def rule_body(people, start=FIRST, end=LAST, late=5, early=7):
    return dict(name='独立验证员工打卡宽限', employee_ids=people, start_date=start.isoformat(),
                end_date=end.isoformat(), late_tolerance=late, early_tolerance=early)


async def draft(client, people, **kwargs):
    response = await client.post(BASE, json=rule_body(people, **kwargs))
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'draft'
    return response.json()


async def change(client, rule, action='activate'):
    return await client.post(f'{BASE}/{rule["id"]}/{action}', json={'reason': '独立核对后办理'})


@pytest.mark.asyncio
async def test_tolerance_rules_apply_to_selected_employees_and_inclusive_days(tolerance_settings):
    s = tolerance_settings
    one, two = s.rs_people
    first_rule = await draft(s.admin, [one])
    competing = await draft(s.admin, [one], start=LAST)
    other = await draft(s.admin, [two], early=25)
    async with s.factory() as db:
        assert await load_active_tolerances(db, [one, two], FIRST, LAST) == {}

    second_client, login = await s.login(is_admin=True)
    assert login.status_code == 200
    responses = await asyncio.gather(change(s.admin, first_rule), change(second_client, competing))
    assert sorted(response.status_code for response in responses) == [200, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()['code'] == 'PUNCH_TOLERANCE_OVERLAP'
    activated = next(response.json() for response in responses if response.status_code == 200)
    assert (await change(s.admin, other)).status_code == 200

    async with s.factory() as db:
        active = await load_active_tolerances(db, [one, two], LAST, LAST + timedelta(days=1))
        assert set(active) == {(one, LAST), (two, LAST)}
        assert (active[one, LAST].id, active[one, LAST].name) == (activated['id'], activated['name'])
        assert (active[one, LAST].late_tolerance, active[one, LAST].early_tolerance) == (5, 7)
        assert (active[two, LAST].id, active[two, LAST].early_tolerance) == (other['id'], 25)
        assert not await load_active_tolerances(db, [], FIRST, LAST)
    stopped = await change(s.admin, activated, 'deactivate')
    assert stopped.status_code == 200 and stopped.json()['status'] == 'inactive'
    assert (await change(s.admin, activated)).status_code == 409
    async with s.factory() as db:
        assert not await load_active_tolerances(db, [one], FIRST, LAST)
        row = await db.get(Rule, activated['id'])
        assert row.activation_reason == row.deactivation_reason == '独立核对后办理'
        assert row.activated_by == row.deactivated_by == s.aid


@pytest.mark.asyncio
async def test_tolerance_settings_require_all_employees_in_scope_and_separate_permissions(tolerance_settings):
    s = tolerance_settings
    one, two = s.rs_people
    single = await draft(s.admin, [one])
    mixed = await draft(s.admin, [two, one])
    assert mixed['employee_ids'] == sorted([one, two])
    reader = await login_role(s, permissions=['attendance:read'])
    response = await reader.get(BASE)
    assert response.status_code == 200 and response.json() == [single]
    assert (await reader.post(BASE, json=rule_body([one]))).status_code == 403

    writer = await login_role(s, permissions=PERMISSIONS[:2])
    assert (await change(writer, single)).json()['permission'] == 'attendance:calculate'
    assert (await writer.post(BASE, json=rule_body([one, two]))).status_code == 404
    for body in (rule_body([]), rule_body([one, one]), rule_body([one], late=True),
                 rule_body([one], end=FIRST + timedelta(days=366))):
        assert (await writer.post(BASE, json=body)).status_code == 422
    assert (await draft(writer, [one], end=FIRST + timedelta(days=365), late=0, early=1440))['status'] == 'draft'

    manager = await login_role(s)
    assert (await change(manager, mixed)).status_code == 404
    outside = await manager.post(f'{BASE}/{single["id"]}/activate', json={'reason': '  '})
    assert outside.status_code == 422
    assert (await change(manager, single)).status_code == 200


@pytest.mark.asyncio
async def test_same_shift_shows_actual_minutes_and_only_flags_above_each_employees_limit(tolerance_settings):
    s = tolerance_settings
    one, two = s.rs_people
    second_day = FIRST + timedelta(days=1)
    days = (FIRST, second_day)
    prefix = s.rs_group_names[0][:20]
    async with s.factory.begin() as db:
        shift = AttendanceShift(code=prefix, name='宽限核对固定班', start_minute=540, end_minute=1080,
                                late_tolerance_minutes=2, early_tolerance_minutes=2)
        db.add(shift)
        await db.flush()
        shift_id = shift.id
        for employee in (one, two):
            for day, lateness in zip(days, (8, 5)):
                db.add(ShiftSchedule(employee_id=employee, work_date=day, shift_id=shift_id))
                for side, minute in [('punch_in', 540 + lateness), ('punch_out', 1073)]:
                    external_id = f'{prefix}-{employee}-{day}-{side}'
                    db.add(PunchRecord(employee_id=employee, work_date=day, punch_type=side,
                                       punch_minute=minute, source_system='tolerance_test',
                                       external_id=external_id, content_hash=sha256(external_id.encode()).hexdigest()))
    dates = dict(start_date=FIRST.isoformat(), end_date=second_day.isoformat())
    try:
        first = await draft(s.admin, [one], end=second_day)
        second = await draft(s.admin, [two], end=second_day, late=10)
        assert (await change(s.admin, first)).status_code == 200
        assert (await change(s.admin, second)).status_code == 200

        computed = await s.admin.post('/api/v1/attendance/calculate', json={**dates, 'employee_ids': [one, two]})
        assert computed.status_code == 200, computed.text
        assert computed.json()['computed_days'] == 4
        for employee, should_flag in ((one, True), (two, False)):
            result = await s.admin.get('/api/v1/attendance/records', params={**dates, 'employee_id': employee})
            assert result.status_code == 200, result.text
            items = {item['work_date']: item for item in result.json()['items']}
            day_one, day_two = (items[str(day)] for day in days)
            assert (day_one['actual_late_minutes'], day_two['actual_late_minutes']) == (8, 5)
            assert (day_one['late_abnormal'], day_two['late_abnormal']) == (should_flag, False)
            assert day_one['actual_early_leave_minutes'] == 7 and day_one['early_leave_abnormal'] is False
            # 班次原有的工资计算输入仍可复算。
            assert (day_one['late_minutes'], day_two['late_minutes'], day_one['early_leave_minutes']) == (6, 3, 5)
            filtered = await s.admin.get('/api/v1/attendance/records', params={
                **dates, 'employee_id': employee, 'exception_only': True,
            })
            assert filtered.status_code == 200, filtered.text
            assert [row['work_date'] for row in filtered.json()['items']] == ([str(FIRST)] if should_flag else [])

        employee = await login_role(s, scope='self', permissions=['portal:access'])
        own = await employee.get('/api/v1/my/attendance/summary', params={'period': '2027-03'})
        assert own.status_code == 200, own.text
        assert [(r['work_date'], r['actual_late_minutes'], r['late_abnormal'])
                for r in own.json()['days']] == [(str(FIRST), 8, True)]
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id.in_([one, two])))
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id.in_([one, two])))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id.in_([one, two])))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == shift_id))


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['activate', 'deactivate'])
@pytest.mark.parametrize('locked_by', ['attendance', 'payroll'])
async def test_tolerance_transition_keeps_locked_attendance_and_payroll(tolerance_settings, action, locked_by):
    s = tolerance_settings
    employee = s.rs_people[0]
    rule = await draft(s.admin, [employee], start=FIRST, end=FIRST)
    if action == 'deactivate':
        assert (await change(s.admin, rule)).status_code == 200
    async with s.factory.begin() as db:
        if locked_by == 'attendance':
            await lock_sources(db)
            lock, _ = await stage_lock(db, name='合成考勤锁定', start=FIRST, end=FIRST,
                                       employee_ids=[employee], reason='隔离验证', actor_id=s.aid)
            ids = (lock.id,)
        else:
            month = '2027-04'
            basis = dict(assignment_id=7, pay_month=month, start_date='2027-03-26', end_date='2027-04-25')
            scheme = SalaryScheme(code=s.rs_group_names[0][:24], name='宽限锁定工资样本', effective_from=FIRST)
            db.add(scheme)
            await db.flush()
            task = PayrollTask(period=month, scheme_id=scheme.id, status='locked',
                               idempotency_key=s.rs_group_names[0])
            db.add(task)
            await db.flush()
            detail = PayrollDetail(task_id=task.id, employee_id=employee, period=month, status='locked',
                                   net_pay=Decimal('3100.01'), attendance_period_basis=basis)
            db.add(detail)
            await db.flush()
            ids = (detail.id, task.id, scheme.id)

    try:
        denied = await change(s.admin, rule, action)
        expected_code = 'ATTENDANCE_PERIOD_LOCKED' if locked_by == 'attendance' else 'PUNCH_TOLERANCE_PAYROLL_LOCKED'
        assert denied.status_code == 409 and denied.json()['code'] == expected_code, denied.text
        async with s.factory() as db:
            stored = await db.get(Rule, rule['id'])
            assert stored.status == ('draft' if action == 'activate' else 'active')
            assert stored.deactivation_reason is None
            if locked_by == 'payroll':
                detail = await db.get(PayrollDetail, ids[0])
                assert detail.net_pay == Decimal('3100.01') and detail.attendance_period_basis == basis
    finally:
        async with s.factory.begin() as db:
            if locked_by == 'attendance':
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == ids[0]))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == ids[0]))
            else:
                for model, item_id in zip((PayrollDetail, PayrollTask, SalaryScheme), ids):
                    await db.execute(delete(model).where(model.id == item_id))
