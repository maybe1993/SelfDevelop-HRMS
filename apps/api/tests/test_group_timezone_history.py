"""用正常考勤角色登录核对生效日期、权限、锁定和并发保存。"""
import asyncio
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendanceGroup
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.payroll import PayrollDetail, PayrollTask, SalaryScheme
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from app.services.attendance_locks import stage_lock
from tests.rbac_client import patch_role
from tests.test_insurance_piecework_visibility import role_login
from tests.test_remaining_attendance_settings_waiting_access import accounts, remaining_settings_writer  # noqa: F401

SETTINGS = '/api/v1/attendance/settings'
HISTORY = SETTINGS + '/group-timezone-effective'
GROUPS = SETTINGS + '/groups'
PERMISSIONS = ['attendance:read', 'attendance:write']
MARCH_31 = date(2027, 3, 31)
APRIL_1 = MARCH_31 + timedelta(days=1)
APRIL_2 = APRIL_1 + timedelta(days=1)
LEGACY = 'UTC+8'
NEW_YORK = 'America/New_York'
LONDON = 'Europe/London'


@pytest_asyncio.fixture
async def timezone_history(remaining_settings_writer):
    s = remaining_settings_writer
    s.a = s.admin
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(
                AttendanceGroupTimezoneHistory.employee_id.in_(s.rs_people)))
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == s.rs_group))


def draft(s, day=APRIL_1, timezone=LEGACY, people=None):
    return dict(group_id=s.rs_group, employee_ids=people if people is not None else [s.rs_people[0]],
                effective_date=day.isoformat(), expected_timezone=timezone)


async def history(client, employee, on_day=None):
    params = {'employee_id': employee}
    if on_day is not None:
        params['schedule_date'] = on_day.isoformat()
    return await client.get(HISTORY, params=params)


async def settings_role(s, scope='dept', permissions=PERMISSIONS):
    assert (await patch_role(s.a, s.rid, {'data_scope_type': scope})).status_code == 200
    client = await role_login(s, permissions, {})
    me = (await client.get('/api/v1/auth/me')).json()
    assert set(me['permissions']) == set(permissions) and me['is_super'] is False
    assert client.cookies.get('session_id')
    return client


async def edit_group(s, actor, timezone, *, name=None, people=None):
    body = dict(name=name or s.rs_group_names[0], calendar_id=s.rs_calendars[0], timezone=timezone,
                scope_type='employee', scope_values=people if people is not None else [s.rs_people[0]])
    result = await actor.put(f'{GROUPS}/{s.rs_group}', json=body)
    assert result.status_code == 200


async def versions(s):
    async with s.factory() as db:
        rows = (await db.scalars(select(AttendanceGroupTimezoneHistory).where(
            AttendanceGroupTimezoneHistory.employee_id.in_(s.rs_people)).order_by(
            AttendanceGroupTimezoneHistory.employee_id, AttendanceGroupTimezoneHistory.effective_date))).all()
        return [(r.id, r.employee_id, r.group_id, r.group_name, r.timezone, r.effective_date,
                 r.scope_snapshot, r.created_by) for r in rows]


@pytest.mark.asyncio
async def test_timezone_catalog_is_available_to_read_only_attendance_role(timezone_history):
    s = timezone_history
    endpoint = SETTINGS + '/group-timezones'
    manager = await settings_role(s)
    response = await manager.get(endpoint)
    assert response.status_code == 200, response.text
    catalog = response.json()
    regions = catalog['regions']
    assert set(catalog) == {'regions'}
    assert len(regions) == len(set(regions))
    assert {'Asia/Shanghai', NEW_YORK, LONDON} <= set(regions)

    readonly = await settings_role(s, permissions=['attendance:read'])
    response = await readonly.get(endpoint)
    assert response.status_code == 200 and response.json() == catalog
    employee = await settings_role(s, permissions=['portal:access'])
    denied = await employee.get(endpoint)
    assert denied.status_code == 403
    assert denied.json()['permission'] == 'attendance:read'
    independent = await settings_role(s, permissions=['attendance:read'])
    assert independent.cookies['session_id'] != readonly.cookies['session_id']
    response = await independent.get(endpoint)
    assert response.status_code == 200 and response.json() == catalog


@pytest.mark.asyncio
async def test_department_hr_records_start_day_and_reads_old_timezone_after_group_and_department_change(timezone_history):
    s = timezone_history
    manager = await settings_role(s)
    employee = s.rs_people[0]
    blank = await history(manager, employee, MARCH_31)
    assert blank.status_code == 200 and blank.json()['effective'] is None
    assert blank.json()['items'] == []

    old = await manager.post(HISTORY, json=draft(s, MARCH_31))
    assert old.status_code == 201
    old_record, = old.json()['items']
    await edit_group(s, manager, NEW_YORK, name='合成纽约分组')
    stale = await manager.post(HISTORY, json=draft(s, APRIL_1))
    assert stale.status_code == 409 and stale.json()['code'] == 'GROUP_TIMEZONE_CONFLICT'
    assert (await history(manager, employee, APRIL_1)).json()['effective'] == old_record
    new = await manager.post(HISTORY, json=draft(s, APRIL_1, NEW_YORK))
    assert new.status_code == 201 and new.json()['unchanged'] is False
    new_record, = new.json()['items']
    assert new_record['group_name'] == '合成纽约分组' and new_record['timezone'] == NEW_YORK

    original = await versions(s)
    assert [row[4:6] for row in original] == [(LEGACY, MARCH_31), (NEW_YORK, APRIL_1)]
    assert all(row[6]['employee_department_id'] == s.rs_departments[0] and row[7] == s.uid for row in original)
    await edit_group(s, s.a, LONDON, name=s.rs_group_names[0], people=[s.rs_people[1]])
    async with s.factory.begin() as db:
        person = await db.get(Employee, employee)
        person.department_id = s.rs_departments[1]
    observer, result = await s.login()
    assert result.status_code == 200
    assert observer.cookies.get('session_id') != manager.cookies.get('session_id')
    assert (await history(observer, employee, MARCH_31)).json()['effective'] == old_record
    assert (await history(observer, employee, APRIL_1)).json()['effective'] == new_record
    assert (await history(observer, employee, MARCH_31-timedelta(days=1))).json()['effective'] is None
    assert await versions(s) == original


@pytest.mark.asyncio
async def test_read_only_scope_and_group_scope_fail_before_any_record_is_created(timezone_history):
    s = timezone_history
    reader = await settings_role(s, permissions=['attendance:read'])
    assert (await history(reader, s.rs_people[0])).status_code == 200
    assert (await reader.post(HISTORY, json=draft(s))).status_code == 403

    manager = await settings_role(s)
    assert (await history(manager, s.rs_people[1])).status_code == 404
    mixed = await manager.post(HISTORY, json=draft(s, people=s.rs_people))
    assert mixed.status_code == 404 and await versions(s) == []

    company = await settings_role(s, 'company')
    outside_group = await company.post(HISTORY, json=draft(s, people=s.rs_people))
    assert outside_group.status_code == 409 and await versions(s) == []
    await edit_group(s, s.a, LEGACY, people=s.rs_people)
    limited = await settings_role(s)
    invisible_group = await limited.post(HISTORY, json=draft(s))
    assert invisible_group.status_code == 404 and await versions(s) == []


@pytest.mark.asyncio
async def test_identical_concurrent_requests_save_once_and_different_same_day_reports_conflict(timezone_history):
    s = timezone_history
    manager = await settings_role(s)
    second, login = await s.login()
    assert login.status_code == 200
    same_body = draft(s)
    responses = await asyncio.gather(manager.post(HISTORY, json=same_body), second.post(HISTORY, json=same_body))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert sorted(response.json()['unchanged'] for response in responses) == [False, True]
    assert responses[0].json()['items'] == responses[1].json()['items']
    original = await versions(s)
    assert len(original) == 1
    await edit_group(s, manager, NEW_YORK)
    conflict = await second.post(HISTORY, json=draft(s, timezone=NEW_YORK))
    assert conflict.status_code == 409 and conflict.json()['code'] == 'GROUP_TIMEZONE_CONFLICT'
    another = await second.post(HISTORY, json=same_body)
    assert another.status_code == 200 and another.json()['items'] == responses[0].json()['items']
    assert await versions(s) == original


@pytest.mark.asyncio
async def test_lock_after_effective_day_blocks_open_ended_change_but_not_separate_previous_shift(timezone_history):
    s = timezone_history
    manager = await settings_role(s)
    employee = s.rs_people[0]
    amendment = await manager.post(HISTORY, json=draft(s, APRIL_2))
    assert amendment.status_code == 201
    saved, = amendment.json()['items']
    async with s.factory.begin() as db:
        await lock_sources(db)
        lock, _ = await stage_lock(db, name='海外时区锁定样本', start=APRIL_2, end=APRIL_2,
                                   employee_ids=[employee], reason='合成锁定', actor_id=s.aid)
        lock_id = lock.id
    try:
        first = await manager.post(HISTORY, json=draft(s, APRIL_1))
        assert first.status_code == 201
        old_rows = await versions(s)
        # 没有更新的生效记录时，本次拟写入会影响后续日期，不能越过锁定。
        later = APRIL_2 + timedelta(days=3)
        async with s.factory.begin() as db:
            await lock_sources(db)
            next_lock, _ = await stage_lock(db, name='后续海外时区锁定样本', start=later, end=later,
                                            employee_ids=[employee], reason='合成后续锁定', actor_id=s.aid)
            next_lock_id = next_lock.id
        try:
            rejected = await manager.post(HISTORY, json=draft(s, APRIL_2+timedelta(days=1)))
            assert rejected.status_code == 409 and rejected.json()['code'] == 'ATTENDANCE_PERIOD_LOCKED'
            assert await versions(s) == old_rows
            assert (await history(manager, employee, APRIL_2)).json()['effective'] == saved
        finally:
            async with s.factory.begin() as db:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == next_lock_id))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == next_lock_id))
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == lock_id))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id == lock_id))


@pytest.mark.asyncio
async def test_locked_payroll_uses_its_saved_cross_month_attendance_window(timezone_history):
    s = timezone_history
    manager = await settings_role(s)
    employee = s.rs_people[0]
    basis = dict(assignment_id=7, pay_month='2027-04', start_date='2027-03-26', end_date='2027-04-25')
    async with s.factory.begin() as db:
        scheme = SalaryScheme(code=s.rs_group_names[0][:24], name='时区锁定工资样本', effective_from=MARCH_31)
        db.add(scheme)
        await db.flush()
        task = PayrollTask(period='2027-04', scheme_id=scheme.id, status='locked', idempotency_key=s.rs_group_names[0])
        db.add(task)
        await db.flush()
        detail = PayrollDetail(task_id=task.id, employee_id=employee, period=task.period, status='locked',
                               net_pay=Decimal('3100.01'), attendance_period_basis=basis)
        db.add(detail)
        await db.flush()
        task_id, scheme_id, detail_id = task.id, scheme.id, detail.id
    try:
        rejected = await manager.post(HISTORY, json=draft(s, MARCH_31))
        assert rejected.status_code == 409 and '已锁定工资' in rejected.json()['message']
        assert await versions(s) == []
        async with s.factory() as db:
            original = await db.get(PayrollDetail, detail_id)
            assert original.net_pay == Decimal('3100.01') and original.attendance_period_basis == basis
        opened = await manager.post(HISTORY, json=draft(s, date(2027, 4, 26)))
        assert opened.status_code == 201
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollDetail).where(PayrollDetail.id == detail_id))
            await db.execute(delete(PayrollTask).where(PayrollTask.id == task_id))
            await db.execute(delete(SalaryScheme).where(SalaryScheme.id == scheme_id))
