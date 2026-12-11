"""实际等待期间撤销考勤重算权限，规则和旧日报须保持原值。"""
import asyncio

import pytest
from sqlalchemy import delete, select, text

from app.models.attendance import DailyAttendance
from app.models.attendance_punch_tolerance import (
    AttendancePunchTolerance as Rule,
    AttendancePunchToleranceEmployee as Member,
)
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from tests.rbac_client import patch_role
from tests.test_attendance_punch_tolerance import (
    BASE, FIRST, PERMISSIONS, accounts, change, draft, login_role, remaining_settings_writer, tolerance_settings,
)
from tests.test_training_write_access import wait_for_holder


async def saved_values(s, rule_id, daily_id):
    async with s.factory() as db:
        rule = await db.get(Rule, rule_id)
        daily = await db.get(DailyAttendance, daily_id)
        members = tuple(await db.scalars(select(Member.employee_id)
            .where(Member.rule_id == rule_id).order_by(Member.employee_id)))
        return members, tuple(
            {column.name: getattr(row, column.name) for column in row.__table__.columns}
            for row in (rule, daily)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(('action', 'waiting_on'), [('activate', 'sources'), ('deactivate', 'employee')])
async def test_waiting_tolerance_transition_rechecks_revoked_calculate_permission(tolerance_settings, action, waiting_on):
    s = tolerance_settings
    employee_id = s.rs_people[0]
    rule = await draft(s.admin, [employee_id], start=FIRST, end=FIRST)
    if action == 'deactivate':
        active = await change(s.admin, rule)
        assert active.status_code == 200, active.text
        rule = active.json()

    writer = await login_role(s, scope='dept')
    before_access = await writer.get('/api/v1/auth/me')
    assert before_access.status_code == 200 and 'attendance:calculate' in before_access.json()['permissions']
    admin, login = await s.login(is_admin=True)
    assert login.status_code == 200 and admin.cookies.get('session_id') != writer.cookies.get('session_id')

    async with s.factory.begin() as db:
        daily = DailyAttendance(employee_id=employee_id, work_date=FIRST, standard_minutes=480,
                                actual_minutes=465, late_minutes=6, early_leave_minutes=5,
                                actual_late_minutes=8, actual_early_leave_minutes=7, exceptions='late')
        db.add(daily)
        await db.flush()
        daily_id = daily.id

    try:
        before = await saved_values(s, rule['id'], daily_id)
        async with s.factory() as blocker:
            if waiting_on == 'sources':
                await lock_sources(blocker)
            else:
                await blocker.scalar(select(Employee.id).where(Employee.id == employee_id).with_for_update())
            pid = await blocker.scalar(text('SELECT pg_backend_pid()'))
            pending = asyncio.create_task(change(writer, rule, action))
            try:
                await wait_for_holder(s, pid, pending)
                revoked = await patch_role(admin, s.rid, {'permission_codes': PERMISSIONS[:2]})
                assert revoked.status_code == 200, revoked.text
                assert not pending.done()
            finally:
                await blocker.rollback()
                denied = await asyncio.wait_for(pending, 30)
        assert denied.status_code == 401 and denied.json()['code'] == 'UNAUTHENTICATED', denied.text

        reader, login = await s.login()
        assert login.status_code == 200 and reader.cookies.get('session_id') != writer.cookies.get('session_id')
        fresh_denial = await change(reader, rule, action)
        assert fresh_denial.status_code == 403 and fresh_denial.json()['permission'] == 'attendance:calculate'
        listing = await reader.get(BASE)
        assert listing.status_code == 200 and next(row for row in listing.json() if row['id'] == rule['id']) == rule
        records = await reader.get('/api/v1/attendance/records', params={
            'employee_id': employee_id, 'start_date': str(FIRST), 'end_date': str(FIRST),
        })
        assert records.status_code == 200, records.text
        item, = records.json()['items']
        assert (item['id'], item['actual_minutes'], item['actual_late_minutes'], item['actual_early_leave_minutes']) == (
            daily_id, 465, 8, 7,
        )
        assert await saved_values(s, rule['id'], daily_id) == before
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(DailyAttendance).where(DailyAttendance.id == daily_id))
