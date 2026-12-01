"""独立服务器反例：班次、日历、补卡范围与旧周期标记的真实等待收权。"""
import asyncio
import json
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import (
    AttendanceChange, AttendancePeriod, AttendanceShift, DailyAttendance, LeaveRecord, MakeupRule,
    ShiftSchedule, WorkCalendar,
)
from app.models.system import Department, Employee, User
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import wait_for_holder
from tests.rbac_client import patch_role


@pytest_asyncio.fixture
async def settings_shift_writer(accounts):
    s = accounts
    s.admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    prefix = 'SW-' + uuid4().hex[:12]
    async with s.factory() as db:
        departments = [Department(code=prefix + str(i), name='设置合成部门' + str(i), status='active', level=1)
            for i in range(2)]
        db.add_all(departments)
        await db.flush()
        people = [Employee(employee_no=prefix + str(i), name='设置合成员工' + str(i),
            department_id=departments[i].id, status='active', hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
            for i in range(2)]
        shifts = [AttendanceShift(code=prefix + suffix, name='原班次' + suffix, start_minute=540,
            end_minute=1080, break_start_minute=720, break_end_minute=780, standard_minutes=480,
            crosses_midnight=False, start_day_offset=0, end_day_offset=0, status='active', remark='保留原班次备注')
            for suffix in ['-T', '-C']]
        calendars = [WorkCalendar(name=prefix + '-日历' + str(i), rest_kind='weekly', rest_weekdays='5,6',
            sync_legal_holiday=True, is_default=i == 0) for i in range(2)]
        db.add_all([*people, *shifts, *calendars])
        await db.flush()
        rule = MakeupRule(name=prefix + '-补卡', scope_type='employee', scope_values=json.dumps([people[0].id]))
        period = AttendancePeriod(name=prefix + '-周期', start_day=1, end_day=31, scope_type='department',
            scope_values=json.dumps([departments[0].id]), locked=False)
        # 仅为关联及保留检查准备的结构性来源哨兵；未走审批，不用于计时或工资验收。
        leave = LeaveRecord(employee_id=people[1].id, leave_type='personal', start_date=date(2027, 1, 20),
            end_date=date(2027, 1, 20), start_minute=780, end_minute=810, leave_days=Decimal('.0625'),
            status='approved', reason='保留原请假输入依据')
        db.add(leave)
        await db.flush()
        db.add_all([rule, period,
            ShiftSchedule(employee_id=people[1].id, work_date=date(2027, 1, 20), shift_id=shifts[0].id, source='manual'),
            DailyAttendance(employee_id=people[1].id, work_date=date(2027, 1, 20), shift_id=shifts[0].id,
                standard_minutes=480, actual_minutes=450, late_minutes=30, exceptions='保留原核对结果'),
            AttendanceChange(employee_id=people[1].id, start_date=date(2027, 1, 20), end_date=date(2027, 1, 20),
                leave_record_id=leave.id, special_record_id=None, reason='保留原变更依据'),
        ])
        user = await db.get(User, s.uid)
        user.employee_id = people[0].id
        await db.commit()
        s.ss_people = [person.id for person in people]
        s.ss_departments = [dept.id for dept in departments]
        s.ss_codes = [shift.code for shift in shifts] + [prefix + '-NEW']
        s.ss_shifts = [shift.id for shift in shifts]
        s.ss_calendars = [calendar.id for calendar in calendars]
        s.ss_rule = rule.id
        s.ss_period = period.id
        s.ss_leave = leave.id
        s.ss_rule_name = rule.name
        s.ss_period_name = period.name
        s.ss_calendar_name = calendars[1].name
    try:
        response = await patch_role(s.admin, s.rid, dict(permission_codes=['attendance:read', 'attendance:write'],
            data_scope_type='company'))
        assert response.status_code == 200
        s.worker, response = await s.login()
        assert response.status_code == 200
        yield s
    finally:
        async with s.factory() as db:
            for model in [DailyAttendance, ShiftSchedule, AttendanceChange]:
                await db.execute(delete(model).where(model.employee_id.in_(s.ss_people)))
            await db.execute(delete(LeaveRecord).where(LeaveRecord.id == s.ss_leave))
            await db.execute(delete(MakeupRule).where(MakeupRule.id == s.ss_rule))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == s.ss_period))
            await db.execute(delete(WorkCalendar).where(WorkCalendar.id.in_(s.ss_calendars)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.code.in_(s.ss_codes)))
            user = await db.get(User, s.uid)
            user.employee_id = None
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_(s.ss_people)))
            await db.execute(delete(Department).where(Department.id.in_(s.ss_departments)))
            await db.commit()


async def settings_shift_state(s):
    criteria = [
        (AttendanceShift, AttendanceShift.code.in_(s.ss_codes)),
        (WorkCalendar, WorkCalendar.id.in_(s.ss_calendars)),
        (MakeupRule, MakeupRule.id == s.ss_rule),
        (AttendancePeriod, AttendancePeriod.id == s.ss_period),
        (ShiftSchedule, ShiftSchedule.employee_id.in_(s.ss_people)),
        (DailyAttendance, DailyAttendance.employee_id.in_(s.ss_people)),
        (AttendanceChange, AttendanceChange.employee_id.in_(s.ss_people)),
        (LeaveRecord, LeaveRecord.id == s.ss_leave),
        (Employee, Employee.id.in_(s.ss_people)),
    ]
    result = {}
    async with s.factory() as db:
        for model, condition in criteria:
            rows = (await db.scalars(select(model).where(condition))).all()
            result[model.__tablename__] = {row.id: {column.name: deepcopy(getattr(row, column.name))
                for column in model.__table__.columns} for row in rows}
    return result


TARGET_OPERATIONS = ['shift_time', 'shift_name', 'shift_disable', 'shift_enable', 'calendar_default',
    'makeup_scope', 'period_update', 'period_lock', 'period_unlock']
CASES = [(operation, 'target', change) for operation in TARGET_OPERATIONS for change in ['none', 'permission']]
CASES += [(operation, 'sources', change) for operation in ['shift_create', 'shift_time', 'makeup_scope']
    for change in ['none', 'permission']]
CASES += [(operation, 'target', 'scope') for operation in ['makeup_scope', 'period_update']]


async def settings_operation(s, operation):
    if operation in ['shift_enable', 'period_unlock']:
        async with s.factory() as db:
            if operation == 'shift_enable':
                row = await db.get(AttendanceShift, s.ss_shifts[0])
                row.status = 'disabled'
            else:
                row = await db.get(AttendancePeriod, s.ss_period)
                row.locked = True
            await db.commit()
    if operation == 'calendar_default':
        async with s.factory() as db:
            # 本用例只切换自己的两份日历，不能顺带改隔离库中其他原默认值。
            foreign_default = await db.scalar(select(WorkCalendar.id).where(
                WorkCalendar.is_default.is_(True), WorkCalendar.id.not_in(s.ss_calendars)).limit(1))
            assert foreign_default is None, '隔离库还有其他默认日历，需另行准备，不能改原资料'
    body = dict(code=s.ss_codes[0], name='原班次-T', start_minute=540, end_minute=1080,
        break_start_minute=720, break_end_minute=780)
    if operation == 'shift_create':
        body.update(code=s.ss_codes[2], name='正常新增合成班次')
    elif operation == 'shift_time':
        body['end_minute'] = 1140
    elif operation == 'shift_name':
        body['name'] = '正常仅修改合成班次名称'
    settings = '/api/v1/attendance/settings'
    shift = f'/api/v1/attendance/shifts/{s.ss_shifts[0]}'
    specs = {
        'shift_create': (AttendanceShift, None, 'POST', '/api/v1/attendance/shifts', body, 201),
        'shift_time': (AttendanceShift, s.ss_shifts[0], 'PUT', shift, body, 200),
        'shift_name': (AttendanceShift, s.ss_shifts[0], 'PUT', shift, body, 200),
        'shift_disable': (AttendanceShift, s.ss_shifts[0], 'DELETE', shift, {}, 200),
        'shift_enable': (AttendanceShift, s.ss_shifts[0], 'POST', shift + '/enable', {}, 200),
        'calendar_default': (WorkCalendar, s.ss_calendars[0], 'PUT', f'{settings}/calendars/{s.ss_calendars[1]}',
            dict(name=s.ss_calendar_name, rest_kind='weekly', rest_weekdays='5,6', is_default=True), 200),
        'makeup_scope': (MakeupRule, s.ss_rule, 'PUT', f'{settings}/makeup-rules/{s.ss_rule}',
            dict(name=s.ss_rule_name, scope_type='employee', scope_values=[s.ss_people[1]]), 200),
        'period_update': (AttendancePeriod, s.ss_period, 'PUT', f'{settings}/periods/{s.ss_period}',
            dict(name=s.ss_period_name + '-修改', start_day=1, end_day=31, scope_type='department',
                scope_values=[s.ss_departments[1]], exclude_employee_ids=[s.ss_people[1]]), 200),
        'period_lock': (AttendancePeriod, s.ss_period, 'POST', f'{settings}/periods/{s.ss_period}/lock', {}, 200),
        'period_unlock': (AttendancePeriod, s.ss_period, 'POST', f'{settings}/periods/{s.ss_period}/unlock', {}, 200),
    }
    return specs[operation]


def assert_settings_normal_effect(s, operation, payload, response, before, after):
    expected = deepcopy(before)
    if operation == 'shift_create':
        new_id = response.json()['id']
        assert set(after['attendance_shift']) - set(before['attendance_shift']) == {new_id}
        row = after['attendance_shift'][new_id]
        assert (row['code'], row['name'], row['start_minute'], row['end_minute'], row['standard_minutes'],
            row['break_start_minute'], row['break_end_minute'], row['status'], row['shift_kind'],
            row['start_day_offset'], row['end_day_offset'], row['crosses_midnight']) == (
            s.ss_codes[2], payload['name'], 540, 1080, 480, 720, 780, 'active', 'fixed', 0, 0, False)
        expected['attendance_shift'][new_id] = row
    else:
        if operation.startswith('shift_'):
            table, key = 'attendance_shift', s.ss_shifts[0]
            if operation == 'shift_time':
                expected[table][key].update(end_minute=1140, standard_minutes=540)
            elif operation == 'shift_name':
                expected[table][key]['name'] = payload['name']
            else:
                expected[table][key]['status'] = 'disabled' if operation == 'shift_disable' else 'active'
            assert response.json()['schedule_warning_check']['scope'] == 'visible_employees'
            assert response.json()['schedule_warning_check']['items'] == []
        elif operation == 'calendar_default':
            table, key = 'work_calendar', s.ss_calendars[1]
            old = s.ss_calendars[0]
            expected[table][old]['is_default'] = False
            expected[table][old]['updated_at'] = after[table][old]['updated_at']
            expected[table][key]['is_default'] = True
        elif operation == 'makeup_scope':
            table, key = 'makeup_rule', s.ss_rule
            expected[table][key]['scope_values'] = json.dumps([s.ss_people[1]])
        else:
            table, key = 'attendance_period', s.ss_period
            if operation == 'period_update':
                expected[table][key].update(name=payload['name'], scope_values=json.dumps([s.ss_departments[1]]),
                    exclude_employee_ids=json.dumps([s.ss_people[1]]))
            else:
                expected[table][key]['locked'] = operation == 'period_lock'
        expected[table][key]['updated_at'] = after[table][key]['updated_at']
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,stage,change', CASES)
async def test_settings_and_shift_writes_recheck_after_real_wait(settings_shift_writer, operation, stage, change):
    s = settings_shift_writer
    model, key, method, path, payload, normal_status = await settings_operation(s, operation)
    before = await settings_shift_state(s)
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        if stage == 'sources':
            await holder.execute(text("SELECT pg_advisory_xact_lock(hashtext('hrms-attendance-inputs'))"))
        else:
            await holder.execute(select(model.id).where(model.id == key).with_for_update())
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.worker.request(method, path, json=payload))
        try:
            await wait_for_holder(s, pid, pending)
            if change == 'permission':
                revoked = await patch_role(s.admin, s.rid, {'permission_codes': ['attendance:read']})
            elif change == 'scope':
                revoked = await patch_role(s.admin, s.rid, {'data_scope_type': 'self'})
            else:
                revoked = None
            if revoked is not None:
                assert revoked.status_code == 200
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await settings_shift_state(s)
        print(json.dumps(dict(proof='SETTINGS_SHIFT_WAIT_ACCESS', operation=operation, stage=stage, change=change,
            status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            assert_settings_normal_effect(s, operation, payload, response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        if pending is not None:
            try:
                await asyncio.wait_for(pending, 30)
            except Exception:
                pass
