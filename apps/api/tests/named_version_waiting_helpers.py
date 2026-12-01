"""具名版本真实账号检查的准备与观察；只在服务器隔离库使用。"""
import asyncio
from copy import deepcopy
from datetime import date, timedelta
import json
from uuid import uuid4

import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import (
    AttendanceChange, AttendanceImportBatch, AttendanceMonthSummary, AttendanceShift,
    DailyAttendance, PunchRecord, ShiftSchedule,
)
from app.models.hr import LifecycleEvent, PersonnelProfile
from app.models.system import Department, Employee
from app.services.attendance_freshness import lock_sources
from tests.test_day_period_waiting_access import (
    accounts, payroll_transactions, day_period_writer,  # noqa: F401
    change_day_period_access, day_period_preservation, day_period_state,
    finish_day_period_tasks, observe_day_period_source_wait, post_ok,
)
from tests.test_training_write_access import wait_for_holder


VERSION_DAY = date(2026, 11, 16)
FOUNDATION_MODELS = (Department, AttendanceImportBatch, AttendanceShift, LifecycleEvent, PersonnelProfile)


@pytest_asyncio.fixture
async def named_version_writer(day_period_writer):
    s = day_period_writer
    s.nv_prefix = 'NV-' + uuid4().hex[:12]
    s.nv_department = s.nv_employee = None
    s.nv_models = FOUNDATION_MODELS
    try:
        department = await post_ok(s.admin, '/api/v1/departments', dict(
            code=s.nv_prefix, name='具名版本权限合成部门'), 201)
        s.nv_department = department['id']
        number = s.nv_prefix + '-E'
        employee = await post_ok(s.admin, '/api/v1/hr/employees', dict(
            employee_no=number, name='具名版本权限合成员工', hire_date='2026-11-01',
            department_id=s.nv_department), 201)
        s.nv_employee = employee['id']
        async with s.factory() as db:
            s.nv_shift = await db.scalar(select(ShiftSchedule.shift_id).where(
                ShiftSchedule.employee_id == s.eid).limit(1))
        assert s.nv_shift is not None
        await post_ok(s.admin, '/api/v1/attendance/schedule/assign', dict(items=[dict(
            employee_id=s.nv_employee, work_date=str(VERSION_DAY + timedelta(days=offset)),
            shift_id=s.nv_shift) for offset in (-1, 0, 1)]))
        imported = await post_ok(s.admin, '/api/v1/attendance/import/punches', dict(
            source_system=s.nv_prefix, client_batch_no=s.nv_prefix, mapping_version='v1',
            records=[dict(external_id=s.nv_prefix + side, employee_no=number,
                work_date=str(VERSION_DAY), punch_minute=clock, punch_type=side)
                for side, clock in (('punch_in', '09:00'), ('punch_out', '18:00'))]))
        assert imported['success_rows'] == 2
        result = await post_ok(s.admin, '/api/v1/attendance/calculate', dict(
            employee_ids=[s.nv_employee], start_date=str(VERSION_DAY), end_date=str(VERSION_DAY),
            use_schedule=True))
        assert result['computed_days'] == 1
        async with s.factory() as db:
            row = await db.scalar(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.nv_employee, DailyAttendance.work_date == VERSION_DAY))
            assert row is not None and row.actual_minutes == 480 and not row.is_missing_punch
        yield s
    finally:
        async with s.factory() as db:
            if s.nv_employee is not None:
                for model in (AttendanceChange, AttendanceMonthSummary, DailyAttendance,
                              PunchRecord, ShiftSchedule, LifecycleEvent, PersonnelProfile):
                    await db.execute(delete(model).where(model.employee_id == s.nv_employee))
                await db.execute(delete(Employee).where(Employee.id == s.nv_employee))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system == s.nv_prefix))
            if s.nv_department is not None:
                await db.execute(delete(Department).where(Department.id == s.nv_department))
            await db.commit()


async def named_version_state(s):
    state = await day_period_state(s)
    async with s.factory() as db:
        for model in s.nv_models:
            keys = list(model.__table__.primary_key.columns)
            rows = (await db.scalars(select(model).order_by(*keys))).all()
            state[model.__tablename__] = {tuple(getattr(row, c.name) for c in keys): deepcopy({
                c.name: getattr(row, c.name) for c in model.__table__.columns}) for row in rows}
    return state


def add_expected_version_row(before, after, expected, model, identifier):
    name, key = model.__tablename__, (identifier,)
    assert key not in before[name] and key in after[name]
    row = after[name][key]
    assert row['created_at'] is not None
    expected[name][key] = row
    return row


async def observed_named_source_row_wait(s, holder_pid, model, pending):
    await wait_for_holder(s, holder_pid, pending)
    async with s.factory() as db:
        rows = (await db.execute(text("""
            SELECT a.query FROM pg_stat_activity a
            WHERE a.datname=current_database() AND a.wait_event_type='Lock'
              AND :holder=ANY(pg_blocking_pids(a.pid))
        """), {'holder': holder_pid})).mappings().all()
    assert len(rows) == 1
    assert model.__tablename__ in rows[0]['query'] and 'FOR UPDATE' in rows[0]['query'].upper()
    assert not pending.done(), '必须实际等待本次来源行的数据库锁'


async def run_named_version_wait(s, operation, change, command, normal_effect, *,
                                 proof, source_row=None):
    path, body, status = command
    before = await named_version_state(s)
    holder = s.factory()
    pending = revocation = None
    stage = 'source_row_for_update' if source_row is not None else 'attendance_input_advisory'
    try:
        await holder.begin()
        if source_row is None:
            await lock_sources(holder)
        else:
            model, identifier = source_row
            assert await holder.scalar(select(model.id).where(model.id == identifier).with_for_update()) == identifier
        holder_pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.dp_worker.post(path, json=body))

        async def observe():
            if source_row is None:
                await observe_day_period_source_wait(s, holder_pid, pending)
            else:
                await observed_named_source_row_wait(s, holder_pid, source_row[0], pending)

        try:
            await observe()
            if change == 'permission':
                revocation = asyncio.create_task(change_day_period_access(s, change))
                try:
                    await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('实际业务锁等待时撤权未完成；属于准备限制，不据此判断权限问题') from None
                await observe()
            else:
                assert change == 'none'
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await named_version_state(s)
        print(json.dumps(dict(proof=proof, operation=operation, change=change, stage=stage,
            actual_wait=True, status=response.status_code, all_records_unchanged=before == after,
            changed_tables=[name for name in before if before[name] != after[name]],
            **day_period_preservation(before, after))))
        assert response.status_code == (status if change == 'none' else 401)
        if change == 'none':
            normal_effect(s, operation, response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        await finish_day_period_tasks(revocation, pending)
