"""排班、重算和月报：真实账号在输入闸门或员工记录等待期间被收权。"""
import asyncio
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import (
    AttendanceChange, AttendanceImportBatch, AttendanceMonthSummary, AttendanceShift,
    DailyAttendance, PunchRecord, ShiftSchedule,
)
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.hr import LifecycleEvent, PersonnelProfile
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer, wait_for_holder


DAY = date(2026, 12, 31)
SENTINEL_DAY = date(2026, 11, 30)
PERIOD = '2026-12'
LOCKS = '/api/v1/attendance/settings/period-locks'
CASES = (
    ('assign', 'sources'), ('cycle', 'sources'), ('clear', 'sources'),
    ('calculate', 'sources'), ('report', 'sources'),
    ('calculate', 'employee'), ('report', 'employee'),
)
PERMISSIONS = ['attendance:read', 'attendance:write', 'attendance:calculate']


async def post_ok(client, path, body, expected=200):
    response = await client.post(path, json=body)
    assert response.status_code == expected, response.text
    return response.json()


def calculate_body(employee_id, day=DAY):
    return dict(employee_ids=[employee_id], start_date=str(day), end_date=str(day), use_schedule=True)


@pytest_asyncio.fixture
async def attendance_writer(training_writer):
    s = training_writer
    s.attendance_prefix = 'AW-' + uuid4().hex[:12]
    s.attendance_target = None
    s.attendance_shifts = []
    s.attendance_lock = None
    s.attendance_sentinel = s.people[2]
    try:
        # 日期由实际入职接口保存；目标月仅最后一天在职，无需造整月日报。
        employee = await post_ok(s.admin, '/api/v1/hr/employees', dict(
            employee_no=s.attendance_prefix, name='考勤等待权限专用合成员工',
            hire_date=str(DAY), department_id=s.departments[1]), 201)
        s.attendance_target = employee['id']
        for end_minute, suffix in ((1080, '-8H'), (1020, '-7H')):
            shift = await post_ok(s.admin, '/api/v1/attendance/shifts', dict(
                code=s.attendance_prefix + suffix, name='考勤权限合成班次' + suffix,
                start_minute=540, end_minute=end_minute,
                break_start_minute=720, break_end_minute=780,
                late_tolerance_minutes=0, early_tolerance_minutes=0), 201)
            s.attendance_shifts.append(shift['id'])
        await post_ok(s.admin, '/api/v1/attendance/schedule/assign', dict(items=[
            dict(employee_id=eid, work_date=str(day), shift_id=s.attendance_shifts[0])
            for eid, day in ((s.attendance_target, DAY), (s.attendance_sentinel, SENTINEL_DAY))]))
        async with s.factory() as db:
            sentinel = await db.get(Employee, s.attendance_sentinel)
            numbers = {s.attendance_target: s.attendance_prefix, s.attendance_sentinel: sentinel.employee_no}
        punches = [dict(external_id=f'{s.attendance_prefix}-{eid}-{side}',
                        employee_no=numbers[eid], work_date=str(day), punch_minute=clock,
                        punch_type=side)
                   for eid, day in ((s.attendance_target, DAY), (s.attendance_sentinel, SENTINEL_DAY))
                   for side, clock in (('punch_in', '09:00'), ('punch_out', '18:00'))]
        imported = await post_ok(s.admin, '/api/v1/attendance/import/punches', dict(
            source_system=s.attendance_prefix, client_batch_no=s.attendance_prefix,
            mapping_version='v1', records=punches))
        assert imported['success_rows'] == 4
        for eid, day in ((s.attendance_target, DAY), (s.attendance_sentinel, SENTINEL_DAY)):
            result = await post_ok(s.admin, '/api/v1/attendance/calculate', calculate_body(eid, day))
            assert result['computed_days'] == 1
        report = await post_ok(s.admin, '/api/v1/attendance/monthly-report/generate?period=' + PERIOD, {})
        assert report['count'] == 1
        # 与本批日期无关的另一人保留手工结果和备注，再真实锁定。
        async with s.factory() as db:
            sentinel = await db.scalar(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.attendance_sentinel,
                DailyAttendance.work_date == SENTINEL_DAY))
            sentinel.actual_minutes = 137
            sentinel.late_minutes = 9
            sentinel.exceptions = '管理员手工核对的合成哨兵备注，原样保留'
            await db.commit()
        locked = await post_ok(s.admin, LOCKS, dict(name=s.attendance_prefix + '-KEEP',
            start_date=str(SENTINEL_DAY), end_date=str(SENTINEL_DAY),
            employee_ids=[s.attendance_sentinel], reason='保留另一人已核对的合成日报'), 201)
        s.attendance_lock = locked['id']
        result = await patch_role(s.admin, s.rid, dict(permission_codes=PERMISSIONS, data_scope_type='company'))
        assert result.status_code == 200
        s.attendance_worker, result = await s.login()
        assert result.status_code == 200
        yield s
    finally:
        # 只清本夹具新增资料，不裁剪或删除其他员工的既有资料。
        async with s.factory() as db:
            if s.attendance_lock is not None:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == s.attendance_lock))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == s.attendance_lock))
            ids = [eid for eid in (s.attendance_target, s.attendance_sentinel) if eid is not None]
            for model in (AttendanceMonthSummary, AttendanceChange, DailyAttendance, ShiftSchedule, PunchRecord):
                await db.execute(delete(model).where(model.employee_id.in_(ids)))
            await db.execute(delete(AttendanceImportBatch).where(
                AttendanceImportBatch.source_system == s.attendance_prefix))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(s.attendance_shifts)))
            if s.attendance_target is not None:
                for model in (LifecycleEvent, PersonnelProfile):
                    await db.execute(delete(model).where(model.employee_id == s.attendance_target))
                await db.execute(delete(Employee).where(Employee.id == s.attendance_target))
            await db.commit()


async def prepare_operation(s, operation):
    async with s.factory() as db:
        if operation == 'calculate':
            row = await db.scalar(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.attendance_target, DailyAttendance.work_date == DAY))
            row.actual_minutes, row.late_minutes = 17, 9
            row.exceptions = '待本批重新计算的合成旧结果'
        elif operation == 'report':
            row = await db.scalar(select(AttendanceMonthSummary).where(
                AttendanceMonthSummary.employee_id == s.attendance_target, AttendanceMonthSummary.period == PERIOD))
            row.actual_days = Decimal('9')
        await db.commit()


async def snapshot(s):
    ids = [s.attendance_target, s.attendance_sentinel]
    clauses = {
        Employee: Employee.id.in_([*s.people, s.attendance_target]),
        LifecycleEvent: LifecycleEvent.employee_id == s.attendance_target,
        PersonnelProfile: PersonnelProfile.employee_id == s.attendance_target,
        AttendanceShift: AttendanceShift.id.in_(s.attendance_shifts),
        AttendanceImportBatch: AttendanceImportBatch.source_system == s.attendance_prefix,
        AttendanceLock: AttendanceLock.id == s.attendance_lock,
        AttendanceLockEvent: AttendanceLockEvent.lock_id == s.attendance_lock,
    }
    for model in (ShiftSchedule, PunchRecord, DailyAttendance, AttendanceMonthSummary, AttendanceChange):
        clauses[model] = model.employee_id.in_(ids)
    async with s.factory() as db:
        state = {}
        for model, clause in clauses.items():
            rows = (await db.scalars(select(model).where(clause).order_by(model.id))).all()
            state[model.__tablename__] = {
                row.id: {column.name: deepcopy(getattr(row, column.name))
                         for column in model.__table__.columns} for row in rows}
    # 失效提示由正式只读接口计算，避免自写一套与应用重复的判断。
    response = await s.admin.get('/api/v1/attendance/recalculation-status', params=dict(
        employee_id=s.attendance_target, start_date=str(DAY), end_date=str(DAY)))
    assert response.status_code == 200
    state['recalculation_status'] = response.json()
    response = await s.admin.get('/api/v1/attendance/monthly-report', params=dict(period=PERIOD))
    assert response.status_code == 200
    item = next(row for row in response.json()['items'] if row['employee_id'] == s.attendance_target)
    state['monthly_status'] = {key: item.get(key) for key in ('needs_refresh', 'refresh_message')}
    return state


def command(s, operation):
    if operation == 'assign':
        return 'POST', '/api/v1/attendance/schedule/assign', dict(items=[dict(
            employee_id=s.attendance_target, work_date=str(DAY), shift_id=s.attendance_shifts[1])])
    if operation == 'cycle':
        return 'POST', '/api/v1/attendance/schedule/cycle', dict(employee_ids=[s.attendance_target],
            anchor_date=str(DAY), end_date=str(DAY), pattern=[s.attendance_shifts[1]])
    if operation == 'clear':
        return 'DELETE', (f'/api/v1/attendance/schedule?employee_id={s.attendance_target}'
                          f'&start_date={DAY}&end_date={DAY}'), None
    if operation == 'calculate':
        return 'POST', '/api/v1/attendance/calculate', calculate_body(s.attendance_target)
    assert operation == 'report'
    return 'POST', '/api/v1/attendance/monthly-report/generate?period=' + PERIOD, {}


def target_row(state, table, s):
    found = [row for row in state[table].values() if row['employee_id'] == s.attendance_target]
    assert len(found) == 1
    return found[0]


def assert_normal(s, operation, response, before, after):
    expected = deepcopy(before)
    if operation in ('assign', 'cycle', 'clear'):
        assert response.json()['count' if operation != 'clear' else 'deleted'] == 1
        row = target_row(before, 'shift_schedule', s)
        if operation == 'clear':
            del expected['shift_schedule'][row['id']]
        else:
            updated = after['shift_schedule'][row['id']]['updated_at']
            assert updated > row['updated_at']
            expected['shift_schedule'][row['id']].update(
                updated_at=updated, shift_id=s.attendance_shifts[1], source='manual' if operation == 'assign' else 'cycle')
        assert after['recalculation_status']['pending_count'] == 1
        assert after['monthly_status']['needs_refresh']
        expected['recalculation_status'] = after['recalculation_status']
        expected['monthly_status'] = after['monthly_status']
    elif operation == 'calculate':
        assert response.json()['computed_days'] == 1 and response.json()['skipped_locked_employees'] == []
        row = target_row(after, 'daily_attendance', s)
        original = target_row(before, 'daily_attendance', s)
        assert row['actual_minutes'] == row['standard_minutes'] == 480
        assert row['late_minutes'] == row['early_leave_minutes'] == 0
        assert not row['is_absent'] and not row['is_missing_punch']
        # 与准备阶段实际计算得到的原结果对照，而非重写考勤计算算法。
        restored = deepcopy(s.attendance_current_daily)
        restored['calculated_at'] = row['calculated_at']
        # 重算的 ON CONFLICT 明确更新计算时刻，保留旧行 updated_at。
        restored['updated_at'] = original['updated_at']
        assert row['calculated_at'] >= original['calculated_at']
        assert row == restored
        expected['daily_attendance'][row['id']] = row
        expected['monthly_status'] = after['monthly_status']
        assert after['recalculation_status']['pending_count'] == 0
    else:
        assert response.json()['count'] == 1 and response.json()['period'] == PERIOD
        row = target_row(after, 'attendance_month_summary', s)
        original = target_row(before, 'attendance_month_summary', s)
        restored = deepcopy(s.attendance_current_month)
        restored['calculated_at'] = row['calculated_at']
        restored['updated_at'] = original['updated_at']
        assert row['calculated_at'] >= original['calculated_at']
        assert row == restored and row['actual_days'] == Decimal('1')
        expected['attendance_month_summary'][row['id']] = row
        assert not after['monthly_status']['needs_refresh']
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,waiting', CASES)
@pytest.mark.parametrize('change', ('none', 'permission', 'scope'))
async def test_attendance_management_rechecks_real_login_after_wait(attendance_writer, operation, waiting, change):
    s = attendance_writer
    current = await snapshot(s)
    s.attendance_current_daily = deepcopy(target_row(current, 'daily_attendance', s))
    s.attendance_current_month = deepcopy(target_row(current, 'attendance_month_summary', s))
    assert s.attendance_current_daily['actual_minutes'] == 480
    assert s.attendance_current_month['actual_days'] == Decimal('1')
    assert current['recalculation_status']['pending_count'] == 0
    assert not current['monthly_status']['needs_refresh']
    await prepare_operation(s, operation)
    before = await snapshot(s)
    method, path, payload = command(s, operation)
    holder = s.factory()
    await holder.begin()
    if waiting == 'sources':
        await lock_sources(holder)
    else:
        await holder.execute(select(Employee.id).where(Employee.id == s.attendance_target).with_for_update())
    pid = await holder.scalar(text('SELECT pg_backend_pid()'))
    pending = asyncio.create_task(s.attendance_worker.request(method, path, json=payload))
    try:
        await wait_for_holder(s, pid, pending)
        if change == 'permission':
            changed = await patch_role(s.admin, s.rid, dict(permission_codes=['attendance:read']))
            assert changed.status_code == 200
        elif change == 'scope':
            changed = await patch_role(s.admin, s.rid, dict(data_scope_type='self'))
            assert changed.status_code == 200
    finally:
        await holder.rollback()
        await holder.close()
        response = await asyncio.wait_for(pending, 30)
    after = await snapshot(s)
    print(json.dumps(dict(proof='ATTENDANCE_MANAGEMENT_WAIT_ACCESS', operation=operation,
        waiting=waiting, change=change, status=response.status_code,
        original_records_unchanged=after == before)))
    if change == 'none':
        assert response.status_code == 200, response.text
        assert_normal(s, operation, response, before, after)
    else:
        assert response.status_code in (401, 404), response.text
        assert after == before
