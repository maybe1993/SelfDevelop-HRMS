"""归属、期间锁定和节假日：真实登录在考勤输入闸等待后的权限检查。

只在服务器隔离库运行；本文件的24项只验证业务闸等待，维护事务占表另列。
"""
import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.api.deps import get_current_principal
from app.main import app
from app.models.attendance import (
    AttendanceChange, AttendanceMonthSummary, DailyAttendance, HolidayCalendar,
    PunchRecord, ShiftSchedule,
)
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.day_policy import AttendanceDayPlan, AttendanceDayVersion, AttendanceDayEvent
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import (
    PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem,
    SalaryScheme, TaxLedger,
)
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import Employee, User
from app.services.attendance_freshness import lock_sources
from app.services.day_policy_rules import DEFAULTS
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_training_write_access import wait_for_holder


DAY = date(2026, 12, 15)
KEEP_DAY = date(2026, 11, 20)
DAY_ROOT = '/api/v1/attendance/settings/day-policies'
LOCK_ROOT = '/api/v1/attendance/settings/period-locks'
HOLIDAY_ROOT = '/api/v1/attendance/holidays'
PERMISSIONS = ['attendance:read', 'attendance:write', 'attendance:calculate']
OPERATIONS = ('day_save', 'day_enable', 'day_stop', 'period_lock', 'period_unlock', 'holidays')
CHANGES = ('none', 'permission', 'scope', 'disabled')
MODELS = (
    AttendanceDayPlan, AttendanceDayVersion, AttendanceDayEvent,
    AttendanceLock, AttendanceLockEvent, HolidayCalendar,
    AttendanceChange, AttendanceMonthSummary, DailyAttendance, PunchRecord, ShiftSchedule,
    PayrollTask, PayrollDetail, PayrollDetailItem, PayrollAdjustment, TaxLedger,
    PayrollTaxInput, PayrollTaxPolicy, SalaryProfile, SalaryScheme, SalaryItem,
    EmployeeInsurance, SiPolicy, SiPolicyRate, Employee,
)


async def post_ok(client, path, body, status=200):
    response = await client.post(path, json=body)
    assert response.status_code == status, response.text
    return response.json()


def day_body(s):
    return dict(DEFAULTS, name=s.dp_prefix + '-DAY', scenario='overtime_approval',
        scope_type='employee', scope_values=[s.eid], method='start_day',
        effective_from=str(DAY), effective_to=str(DAY))


def lock_body(s, employee_id=None, suffix='-LOCK', day=DAY):
    return dict(name=s.dp_prefix + suffix, start_date=str(day), end_date=str(day),
        employee_ids=[s.eid if employee_id is None else employee_id], reason='合成资料核对后锁定')


@pytest_asyncio.fixture
async def day_period_writer(payroll_transactions):
    s = payroll_transactions
    s.admin = s.a
    s.dp_prefix = 'DP-' + uuid4().hex[:12]
    s.dp_other = None
    s.dp_holidays = []
    try:
        # 工资与个税样本由正常试算及锁定形成，不直接制造已锁定状态。
        await post_ok(s.admin, f'/api/v1/payroll/tasks/{s.tids[0]}/lock', {})
        async with s.factory() as db:
            task = await db.get(PayrollTask, s.tids[0])
            ledger = await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == s.eid))
            assert task.status == 'locked' and ledger is not None
            assert ledger.cumulative_income > 0 and ledger.cumulative_tax_paid > 0
            person = Employee(employee_no=s.dp_prefix + '-KEEP', name='保持手工考勤的另一位合成员工',
                status='active', hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
            db.add(person)
            await db.flush()
            s.dp_other = person.id
            db.add(DailyAttendance(employee_id=person.id, work_date=KEEP_DAY,
                standard_minutes=480, actual_minutes=137, late_minutes=9,
                exceptions='管理员已手工核对，请保留原结果'))
            # 只选尚未存在、且不在任何既有锁定期间附近的两个日期。
            first = date(2070, 1, 1) + timedelta(days=int(uuid4().hex[:4], 16))
            used = set((await db.scalars(select(HolidayCalendar.holiday_date))).all())
            locks = (await db.scalars(select(AttendanceLock))).all()
            for offset in range(1000):
                chosen = [first + timedelta(days=offset + n) for n in (0, 1)]
                if not any(day in used or any(max(date.min.toordinal(), row.start_date.toordinal() - 1)
                    <= day.toordinal() <= min(date.max.toordinal(), row.end_date.toordinal() + 1)
                    for row in locks) for day in chosen):
                    s.dp_holidays = chosen
                    break
            assert len(s.dp_holidays) == 2, '没有找到独立的节假日合成日期'
            await db.commit()
        keep = await post_ok(s.admin, LOCK_ROOT,
            lock_body(s, s.dp_other, '-KEEP', KEEP_DAY), 201)
        s.dp_keep_lock = keep['id']
        assert (await patch_user(s.admin, s.uid, {'employee_id': s.eid})).status_code == 200
        assert (await patch_role(s.admin, s.rid, dict(
            permission_codes=PERMISSIONS, data_scope_type='company'))).status_code == 200
        s.dp_worker, response = await s.login()
        assert response.status_code == 200 and s.dp_worker.cookies.get('session_id')
        assert get_current_principal not in app.dependency_overrides
        assert 'X-HRMS-Trusted-Attendance-Test' not in s.dp_worker.headers
        current = await s.dp_worker.get('/api/v1/auth/me')
        assert current.status_code == 200
        assert current.json()['user_id'] == s.uid and current.json()['employee_id'] == s.eid
        assert current.json()['is_super'] is False
        yield s
    finally:
        # 只清本夹具的新增范围，不修改既有工资、税费或其他员工。
        async with s.factory() as db:
            versions = select(AttendanceDayVersion.id).where(
                AttendanceDayVersion.snapshot['name'].as_string() == s.dp_prefix + '-DAY')
            plans = list((await db.scalars(select(AttendanceDayVersion.plan_id).where(
                AttendanceDayVersion.id.in_(versions)))).all())
            await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id.in_(versions)))
            await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.id.in_(versions)))
            if plans:
                await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id.in_(plans)))
            lock_ids = select(AttendanceLock.id).where(AttendanceLock.name.in_(
                [s.dp_prefix + '-KEEP', s.dp_prefix + '-LOCK']))
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(lock_ids)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(lock_ids)))
            if s.dp_holidays:
                await db.execute(delete(HolidayCalendar).where(HolidayCalendar.holiday_date.in_(s.dp_holidays)))
            user = await db.get(User, s.uid)
            user.employee_id = None
            await db.flush()
            if s.dp_other is not None:
                await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.dp_other))
                await db.execute(delete(Employee).where(Employee.id == s.dp_other))
            await db.commit()


async def prepare_day_period_operation(s, operation):
    if operation in ('day_enable', 'day_stop'):
        s.dp_version = await post_ok(s.admin, DAY_ROOT, day_body(s), 201)
        if operation == 'day_stop':
            s.dp_version = await post_ok(s.admin, f"{DAY_ROOT}/{s.dp_version['id']}/enabled", dict(
                expected_digest=s.dp_version['digest'], expected_event_id=s.dp_version['event_id']))
    elif operation == 'period_unlock':
        s.dp_lock = await post_ok(s.admin, LOCK_ROOT, lock_body(s), 201)


def day_period_command(s, operation):
    if operation == 'day_save':
        return DAY_ROOT, day_body(s), 201
    if operation in ('day_enable', 'day_stop'):
        action = 'enabled' if operation == 'day_enable' else 'stopped'
        return f"{DAY_ROOT}/{s.dp_version['id']}/{action}", dict(
            expected_digest=s.dp_version['digest'], expected_event_id=s.dp_version['event_id']), 200
    if operation == 'period_lock':
        return LOCK_ROOT, lock_body(s), 201
    if operation == 'period_unlock':
        return f"{LOCK_ROOT}/{s.dp_lock['id']}/unlock", dict(
            expected_event_id=s.dp_lock['event_id'], reason='合成核对完成后重新开放'), 200
    assert operation == 'holidays'
    return HOLIDAY_ROOT, dict(items=[dict(holiday_date=str(day), kind=kind,
        name=s.dp_prefix + suffix, year=day.year)
        for day, kind, suffix in zip(s.dp_holidays, ('holiday', 'workday'), ('-H1', '-H2'))]), 200


async def day_period_state(s):
    async with s.factory() as db:
        state = {}
        for model in MODELS:
            columns = list(model.__table__.primary_key.columns)
            rows = (await db.scalars(select(model).order_by(*columns))).all()
            state[model.__tablename__] = {
                tuple(getattr(row, col.name) for col in columns): deepcopy({
                    col.name: getattr(row, col.name) for col in model.__table__.columns})
                for row in rows}
        return state


def day_period_preservation(before, after):
    money_tables = ('payroll_task', 'payroll_detail', 'payroll_detail_item', 'payroll_adjustment',
        'tax_ledger', 'payroll_tax_input', 'payroll_tax_policy')
    return dict(
        old_rows_unchanged=all(after[table].get(key) == row
            for table, rows in before.items() for key, row in rows.items()),
        payroll_and_tax_unchanged=all(before[table] == after[table] for table in money_tables),
        daily_results_unchanged=before['daily_attendance'] == after['daily_attendance'])


def normal_day_period_effect(s, operation, response, before, after):
    expected = deepcopy(before)
    result = response.json()

    def added(model, identifier):
        table = model.__tablename__
        key = (identifier,)
        assert key not in before[table] and key in after[table]
        row = after[table][key]
        assert row['created_at'] is not None
        expected[table][key] = row
        return row

    if operation == 'day_save':
        version = added(AttendanceDayVersion, result['id'])
        plan = added(AttendanceDayPlan, result['plan_id'])
        assert version['plan_id'] == plan['id'] and version['version'] == 1
        assert version['created_by'] == plan['created_by'] == s.uid
        assert version['effective_from'] == version['effective_to'] == DAY
        assert version['snapshot'] == {k: v for k, v in day_body(s).items()
            if k not in ('effective_from', 'effective_to')}
        assert version['digest'] == result['digest'] and result['state'] == 'preview_only'
    elif operation in ('day_enable', 'day_stop'):
        row = added(AttendanceDayEvent, result['event_id'])
        action = 'enabled' if operation == 'day_enable' else 'stopped'
        assert row['version_id'] == s.dp_version['id'] and row['action'] == result['state'] == action
        assert row['actor_id'] == s.uid and result['idempotent'] is False
    elif operation == 'period_lock':
        row = added(AttendanceLock, result['id'])
        event = added(AttendanceLockEvent, result['event_id'])
        assert row['name'] == s.dp_prefix + '-LOCK' and row['employee_ids'] == [s.eid]
        assert row['start_date'] == row['end_date'] == DAY and row['created_by'] == s.uid
        assert row['reason'] == lock_body(s)['reason']
        assert event['lock_id'] == row['id'] and event['actor_id'] == s.uid
        assert event['action'] == result['state'] == 'locked' and event['closing_basis'] is None
    elif operation == 'period_unlock':
        event = added(AttendanceLockEvent, result['event_id'])
        assert event['lock_id'] == s.dp_lock['id'] and event['actor_id'] == s.uid
        assert event['action'] == result['state'] == 'unlocked'
        assert event['reason'] == '合成核对完成后重新开放' and event['closing_basis'] is None
        assert len(result['history']) == 2
    else:
        assert operation == 'holidays' and result['count'] == 2
        for day, kind, suffix in zip(s.dp_holidays, ('holiday', 'workday'), ('-H1', '-H2')):
            rows = [row for row in after['holiday_calendar'].values() if row['holiday_date'] == day]
            assert len(rows) == 1
            row = added(HolidayCalendar, rows[0]['id'])
            assert row['kind'] == kind and row['name'] == s.dp_prefix + suffix and row['year'] == day.year
    # 除上述正常新增以外，所有旧行、另一位锁定员工的手工结果和工资税费逐字段保持。
    assert after == expected


async def observe_day_period_source_wait(s, holder_pid, pending):
    await wait_for_holder(s, holder_pid, pending)
    async with s.factory() as db:
        rows = (await db.execute(text("""
            SELECT a.query, a.wait_event,
              EXISTS (SELECT 1 FROM pg_locks h JOIN pg_locks w
                ON h.locktype=w.locktype AND h.classid=w.classid
                  AND h.objid=w.objid AND h.objsubid=w.objsubid
                WHERE h.pid=:holder AND h.granted AND h.locktype='advisory'
                  AND w.pid=a.pid AND NOT w.granted) AS actual_advisory_wait
            FROM pg_stat_activity a
            WHERE a.datname=current_database() AND a.wait_event_type='Lock'
              AND :holder=ANY(pg_blocking_pids(a.pid))
        """), {'holder': holder_pid})).mappings().all()
    assert len(rows) == 1 and rows[0]['actual_advisory_wait']
    assert rows[0]['wait_event'] == 'advisory' and 'hrms-attendance-inputs' in rows[0]['query']
    assert not pending.done(), '本次请求必须仍在考勤输入事务闸等待'


async def change_day_period_access(s, change):
    if change == 'permission':
        response = await patch_role(s.admin, s.rid, {'permission_codes': ['attendance:read']})
    elif change == 'scope':
        response = await patch_role(s.admin, s.rid, {'data_scope_type': 'self'})
    else:
        assert change == 'disabled'
        response = await patch_user(s.admin, s.uid, {'status': 'disabled'})
    assert response.status_code == 200


async def finish_day_period_tasks(*tasks):
    for task in tasks:
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(task), 30)
            except (Exception, asyncio.CancelledError):
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize('change', CHANGES)
async def test_day_period_holiday_rechecks_real_login_after_source_gate_wait(day_period_writer, operation, change):
    s = day_period_writer
    await prepare_day_period_operation(s, operation)
    path, body, normal_status = day_period_command(s, operation)
    before = await day_period_state(s)
    assert before['payroll_task'][(s.tids[0],)]['status'] == 'locked'
    assert any(row['employee_id'] == s.eid for row in before['tax_ledger'].values())
    assert before['attendance_lock'][(s.dp_keep_lock,)]['employee_ids'] == [s.dp_other]
    assert any(row['employee_id'] == s.dp_other and row['actual_minutes'] == 137
        and row['late_minutes'] == 9 for row in before['daily_attendance'].values())
    holder = s.factory()
    pending = revocation = None
    try:
        await holder.begin()
        await lock_sources(holder)
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.dp_worker.post(path, json=body))
        try:
            await observe_day_period_source_wait(s, holder_pid, pending)
            if change != 'none':
                revocation = asyncio.create_task(change_day_period_access(s, change))
                try:
                    await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('事务闸等待时管理员变更未完成；属于准备限制，不据此判断收权问题') from None
                await observe_day_period_source_wait(s, holder_pid, pending)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await day_period_state(s)
        print(json.dumps(dict(proof='DAY_PERIOD_HOLIDAY_SOURCE_WAIT', operation=operation,
            change=change, stage='attendance_input_advisory', actual_wait=True,
            status=response.status_code, all_records_unchanged=after == before,
            changed_tables=[name for name in before if before[name] != after[name]],
            **day_period_preservation(before, after))))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            normal_day_period_effect(s, operation, response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        await finish_day_period_tasks(revocation, pending)
