"""剩余设置首批：真实Cookie、真实来源/行/外键等待；不创建审批或计时来源。"""
import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import AttendanceExempt, AttendanceGroup, PunchMethod, WorkCalendar
from app.models.system import Department, Employee, User
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import wait_for_holder
from tests.rbac_client import patch_role


@pytest_asyncio.fixture
async def remaining_settings_writer(accounts):
    s = accounts
    s.admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    prefix = 'RS-' + uuid4().hex[:12]
    async with s.factory() as db:
        departments = [Department(code=prefix + str(i), name='剩余设置合成部门' + str(i), status='active', level=1)
            for i in range(2)]
        db.add_all(departments)
        await db.flush()
        people = [Employee(employee_no=prefix + str(i), name='剩余设置合成员工' + str(i),
            department_id=departments[i].id, status='active', hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
            for i in range(2)]
        calendars = [WorkCalendar(name=prefix + '-日历' + str(i), rest_kind='weekly', rest_weekdays='5,6',
            sync_legal_holiday=False, is_default=False) for i in range(2)]
        punch = PunchMethod(name=prefix + '-打卡', kind='wifi', wifi_name='原合成无线网络',
            wifi_mac='AA:BB:CC:00:00:01', is_default=False, enabled=True)
        db.add_all([*people, *calendars, punch])
        await db.flush()
        group = AttendanceGroup(name=prefix + '-分组', calendar_id=calendars[0].id,
            punch_method_ids=json.dumps([punch.id]), specialist_user_id=s.uid,
            scope_type='employee', scope_values=json.dumps([people[0].id]))
        exemptions = [AttendanceExempt(target_type='employee', target_id=person.id,
            reason='保留原豁免说明' + str(i)) for i, person in enumerate(people)]
        db.add_all([group, *exemptions])
        user = await db.get(User, s.uid)
        user.employee_id = people[0].id
        await db.commit()
        s.rs_people = [person.id for person in people]
        s.rs_departments = [dept.id for dept in departments]
        s.rs_calendar_names = [calendar.name for calendar in calendars] + [prefix + '-新日历']
        s.rs_calendars = [calendar.id for calendar in calendars]
        s.rs_punch = punch.id
        s.rs_punch_name = punch.name
        s.rs_group = group.id
        s.rs_group_names = [group.name, prefix + '-新分组']
        s.rs_exemptions = [row.id for row in exemptions]
    try:
        response = await patch_role(s.admin, s.rid, {'permission_codes': ['attendance:read', 'attendance:write'],
            'data_scope_type': 'company'})
        assert response.status_code == 200
        s.worker, response = await s.login()
        assert response.status_code == 200 and s.worker.cookies.get('session_id')
        me = await s.worker.get('/api/v1/auth/me')
        assert me.status_code == 200 and not me.json()['is_super']
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.name.in_(s.rs_group_names)))
            await db.execute(delete(AttendanceExempt).where(AttendanceExempt.id.in_(s.rs_exemptions)))
            await db.execute(delete(PunchMethod).where(PunchMethod.id == s.rs_punch))
            await db.execute(delete(WorkCalendar).where(WorkCalendar.name.in_(s.rs_calendar_names)))
            user = await db.get(User, s.uid)
            user.employee_id = None
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_(s.rs_people)))
            await db.execute(delete(Department).where(Department.id.in_(s.rs_departments)))
            await db.commit()


async def remaining_settings_state(s):
    criteria = [
        (WorkCalendar, WorkCalendar.name.in_(s.rs_calendar_names)),
        (PunchMethod, PunchMethod.id == s.rs_punch),
        (AttendanceGroup, AttendanceGroup.name.in_(s.rs_group_names)),
        (AttendanceExempt, AttendanceExempt.id.in_(s.rs_exemptions)),
        (Employee, Employee.id.in_(s.rs_people)),
    ]
    result = {}
    async with s.factory() as db:
        for model, condition in criteria:
            rows = (await db.scalars(select(model).where(condition))).all()
            result[model.__tablename__] = {row.id: {column.name: deepcopy(getattr(row, column.name))
                for column in model.__table__.columns} for row in rows}
    return result


SCENARIOS = [('calendar_create', 'sources'), ('punch_update', 'target'), ('group_create', 'calendar_fk'),
    ('group_update', 'target'), ('group_calendar', 'calendar_fk'), ('exempt_update', 'sources'),
    ('exempt_update', 'target'), ('exempt_delete', 'target')]
CASES = [(operation, stage, change) for operation, stage in SCENARIOS for change in ['none', 'permission']]
CASES += [(operation, 'target', 'scope') for operation in ['group_update', 'exempt_update']]


def remaining_settings_operation(s, operation):
    root = '/api/v1/attendance/settings'
    group = dict(name=s.rs_group_names[0], calendar_id=s.rs_calendars[0],
        punch_method_ids=[s.rs_punch], specialist_user_id=s.uid,
        scope_type='employee', scope_values=[s.rs_people[0]])
    if operation == 'group_create':
        group.update(name=s.rs_group_names[1], calendar_id=s.rs_calendars[1], scope_values=[s.rs_people[1]])
    elif operation == 'group_update':
        group['scope_values'] = [s.rs_people[1]]
    elif operation == 'group_calendar':
        group['calendar_id'] = s.rs_calendars[1]
    specs = {
        'calendar_create': (WorkCalendar, None, 'POST', root + '/calendars', {
            'name': s.rs_calendar_names[2], 'rest_kind': 'weekly', 'rest_weekdays': '5,6',
            'sync_legal_holiday': False, 'is_default': False}, 201),
        'punch_update': (PunchMethod, s.rs_punch, 'PUT', f'{root}/punch-methods/{s.rs_punch}', {
            'name': s.rs_punch_name, 'kind': 'wifi', 'wifi_name': '新合成无线网络',
            'wifi_mac': 'AA:BB:CC:00:00:01'}, 200),
        'group_create': (WorkCalendar, s.rs_calendars[1], 'POST', root + '/groups', group, 201),
        'group_update': (AttendanceGroup, s.rs_group, 'PUT', f'{root}/groups/{s.rs_group}', group, 200),
        'group_calendar': (WorkCalendar, s.rs_calendars[1], 'PUT', f'{root}/groups/{s.rs_group}', group, 200),
        'exempt_update': (AttendanceExempt, s.rs_exemptions[1], 'PUT', f'{root}/exempts/{s.rs_exemptions[1]}', {
            'target_type': 'employee', 'target_id': s.rs_people[1], 'reason': '正常修改合成豁免说明'}, 200),
        'exempt_delete': (AttendanceExempt, s.rs_exemptions[1], 'DELETE', f'{root}/exempts/{s.rs_exemptions[1]}', {}, 200),
    }
    return specs[operation]


def assert_remaining_normal(s, operation, payload, response, before, after):
    expected = deepcopy(before)
    if operation in ['calendar_create', 'group_create']:
        table = 'work_calendar' if operation == 'calendar_create' else 'attendance_group'
        key = response.json()['id']
        assert set(after[table]) - set(before[table]) == {key}
        row = after[table][key]
        if operation == 'calendar_create':
            assert (row['name'], row['rest_kind'], row['rest_weekdays'], row['rest_month_days'],
                row['sync_legal_holiday'], row['holiday_region'], row['rest_shift_id'], row['special_dates'],
                row['is_default']) == (payload['name'], 'weekly', '5,6', None, False, None, None, None, False)
        else:
            assert (row['name'], row['calendar_id'], row['punch_method_ids'], row['specialist_user_id'],
                row['scope_type'], row['scope_values'], row['scope_relation'], row['timezone'], row['status']) == (
                payload['name'], s.rs_calendars[1], json.dumps([s.rs_punch]), s.uid, 'employee',
                json.dumps([s.rs_people[1]]), 'or', 'UTC+8', 'active')
        expected[table][key] = row
    elif operation == 'exempt_delete':
        del expected['attendance_exempt'][s.rs_exemptions[1]]
    else:
        if operation == 'punch_update':
            table, key = 'punch_method', s.rs_punch
            expected[table][key]['wifi_name'] = payload['wifi_name']
        elif operation in ['group_update', 'group_calendar']:
            table, key = 'attendance_group', s.rs_group
            if operation == 'group_update':
                expected[table][key]['scope_values'] = json.dumps([s.rs_people[1]])
            else:
                expected[table][key]['calendar_id'] = s.rs_calendars[1]
        else:
            table, key = 'attendance_exempt', s.rs_exemptions[1]
            expected[table][key]['reason'] = payload['reason']
        expected[table][key]['updated_at'] = after[table][key]['updated_at']
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,stage,change', CASES)
async def test_remaining_settings_recheck_current_access_after_real_wait(remaining_settings_writer, operation, stage, change):
    s = remaining_settings_writer
    model, key, method, path, payload, normal_status = remaining_settings_operation(s, operation)
    before = await remaining_settings_state(s)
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
        after = await remaining_settings_state(s)
        print(json.dumps(dict(proof='REMAINING_SETTINGS_WAIT_ACCESS', operation=operation, stage=stage, change=change,
            status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            assert_remaining_normal(s, operation, payload, response, before, after)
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
