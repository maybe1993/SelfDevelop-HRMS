"""余13入口中9个可实际等待的入口；私有资料夹具也供下一批角色对照复用。"""
import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import (
    AttendanceExempt, AttendancePeriod, ComprehensiveHoursRule, ExceptionAlertRule,
    MakeupRule, OutingRule, PunchMethod, ScheduleCompliance,
)
from app.models.system import Department, Employee, User
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import wait_for_holder
from tests.rbac_client import patch_role


FAMILIES = {
    'punch': (PunchMethod, 'punch-methods'), 'alert': (ExceptionAlertRule, 'alert-rules'),
    'makeup': (MakeupRule, 'makeup-rules'), 'period': (AttendancePeriod, 'periods'),
    'compliance': (ScheduleCompliance, 'compliances'),
    'comprehensive': (ComprehensiveHoursRule, 'comprehensive-hours'),
    'outing': (OutingRule, 'outing-rules'), 'exempt': (AttendanceExempt, 'exempts'),
}
OPERATIONS = ['create_punch', 'create_alert', 'update_alert', 'create_makeup', 'create_period',
    'create_exempt', 'create_compliance', 'update_compliance', 'create_comprehensive',
    'update_comprehensive', 'enable_comprehensive', 'create_outing', 'update_outing']
SCOPED = [op for op in OPERATIONS if op.split('_', 1)[1] not in ['punch', 'alert']]
NO_DATABASE_WAIT = ['create_punch', 'create_alert', 'create_compliance', 'create_comprehensive']
WAITING = [op for op in OPERATIONS if op not in NO_DATABASE_WAIT]
CASES = [(op, change) for op in WAITING for change in ['none', 'permission']]
CASES += [(op, 'scope') for op in WAITING if op in SCOPED]
JSON_FIELDS = {'scope_values', 'exclude_employee_ids', 'reasons', 'wifi_entries'}
DECIMAL_FIELDS = {'weekly_warn_hours', 'period_warn_hours', 'ot_block_hours', 'standard_hours',
    'split_salary_hours', 'split_comp_hours', 'day_hours_ratio', 'defer_max_hours'}


def db_values(payload):
    result = deepcopy(payload)
    for field, value in payload.items():
        if field in JSON_FIELDS:
            result[field] = json.dumps(value, ensure_ascii=False) if value else None
        elif field in DECIMAL_FIELDS and value is not None:
            result[field] = Decimal(str(value))
    return result


def last_payload(s, family, *, foreign=False, create=False):
    target = s.ls_people[2 if foreign else 1]
    name = s.ls_prefix + '-' + family + ('-new' if create else '') + ('-B' if foreign else '')
    scope = dict(scope_type='employee', scope_values=[target])
    if family == 'punch':
        return dict(name=name, kind='wifi', wifi_name='合成办公无线网络', wifi_mac='AA:BB:CC:00:00:02',
            latitude=None, longitude=None, radius_meters=None, wifi_entries=None,
            photo_required=False, is_default=False, enabled=True)
    if family == 'alert':
        return dict(target='employee', alert_type='attendance', alert_time='17:00', cycle='week',
            weekdays='0,1,2,3,4', month_day=None, scope='this_week', channels='app', enabled=True)
    if family == 'makeup':
        return dict(name=name, **scope, is_default=False, allow_makeup=True, allow_both_punches=False,
            allow_punch_correction=False, require_reason=True, reasons=['忘记打卡'], belong_mode='schedule_day',
            monthly_limit=3, monthly_limit_start_day=1, daily_limit=1, defer_days_limit=7,
            deadline_mode='natural_days', next_month_deadline_day=None, allowed_types=None,
            hint_mode='none', hint_recent_days=None, work_time_only=False)
    if family == 'period':
        return dict(name=name, start_day=1, end_day=31, cross_month=False, lock_mode='manual',
            auto_lock_days=None, require_confirm=False, notify_employee=False, pending_doc_action='keep',
            lock_restrict=False, locked_types=None, exclude_employee_ids=[s.ls_people[2 if foreign else 0]],
            scope_type='department', scope_values=[s.ls_departments[1 if foreign else 0]], is_default=False)
    if family == 'compliance':
        return dict(name=name, **scope, edit_window='this_month', edit_window_days=None,
            weekly_warn_hours=35, period_warn_hours=160, ot_block_hours=None,
            no_overlap_consecutive_days=False, rest_day_no_rest_shift=False,
            holiday_no_rest_shift=False, ot_day_rest_only=False, approval_enabled=False,
            notify_employee=False, notify_specialist=False)
    if family == 'comprehensive':
        return dict(name=name, **scope, scope_relation='or', cycle_months=1, standard_hours_mode='fixed',
            standard_hours=160, effective_month='2026-12', prorate_mode='natural_day', settle_mode='current',
            settle_n=None, overtime_out_mode='to_salary', split_salary_hours=None, split_comp_hours=None,
            day_hours_ratio=8, under_hours_mode='ignore', defer_max_hours=None, holiday_hours_mode='natural_day')
    if family == 'outing':
        return dict(name=name, kind='outing', **scope, min_minutes=30, step_minutes=15, max_minutes=240,
            punch_required=False, count_rest_days=False)
    return dict(target_type='employee', target_id=target, reason='独立合成豁免来源')


async def last_role(s, permissions, scope='company'):
    changed = await patch_role(s.admin, s.rid, dict(permission_codes=permissions, data_scope_type=scope))
    assert changed.status_code == 200
    client, response = await s.login()
    assert response.status_code == 200 and client.cookies.get('session_id')
    me = await client.get('/api/v1/auth/me')
    assert me.status_code == 200 and not me.json()['is_super']
    return client


@pytest_asyncio.fixture
async def last_settings_writer(accounts):
    s = accounts
    s.admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    s.ls_prefix = 'L13-' + uuid4().hex[:12]
    s.ls_ids = {}
    s.ls_extra_alert_ids = set()
    async with s.factory() as db:
        departments = [Department(code=s.ls_prefix + str(i), name='末批合成部门' + str(i), status='active', level=1)
            for i in range(2)]
        db.add_all(departments)
        await db.flush()
        people = [Employee(employee_no=s.ls_prefix + str(i), name='末批合成员工' + str(i), status='active',
            department_id=departments[0 if i < 2 else 1].id,
            hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc)) for i in range(3)]
        db.add_all(people)
        await db.flush()
        s.ls_people = [row.id for row in people]
        s.ls_departments = [row.id for row in departments]
        for family, (model, _) in FAMILIES.items():
            if family == 'exempt':
                row = model(target_type='employee', target_id=s.ls_people[0], reason='保留原豁免控制记录')
            else:
                row = model(**db_values(last_payload(s, family)))
                if family == 'comprehensive':
                    row.status = 'disabled'
            db.add(row)
            await db.flush()
            s.ls_ids[family] = row.id
            if family in ['compliance', 'comprehensive', 'outing']:
                other = model(**db_values(last_payload(s, family, foreign=True)))
                if family == 'comprehensive':
                    other.status = 'disabled'
                db.add(other)
                await db.flush()
                s.ls_ids[family + '_foreign'] = other.id
        user = await db.get(User, s.uid)
        user.employee_id = s.ls_people[0]
        await db.commit()
    try:
        roles = await s.admin.get('/api/v1/rbac/roles')
        assert roles.status_code == 200
        previous = next(row['field_visibility'] for row in roles.json() if row['id'] == s.rid)
        changed = await patch_role(s.admin, s.rid, dict(field_visibility={}, expected_field_visibility=previous))
        assert changed.status_code == 200
        s.worker = await last_role(s, ['attendance:read', 'attendance:write'])
        yield s
    finally:
        async with s.factory() as db:
            for family, (model, _) in FAMILIES.items():
                if family == 'exempt':
                    condition = (model.target_type == 'employee') & model.target_id.in_(s.ls_people)
                elif family == 'alert':
                    condition = model.id.in_({s.ls_ids['alert']} | s.ls_extra_alert_ids)
                else:
                    condition = model.name.startswith(s.ls_prefix + '-')
                await db.execute(delete(model).where(condition))
            user = await db.get(User, s.uid)
            user.employee_id = None
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_(s.ls_people)))
            await db.execute(delete(Department).where(Department.id.in_(s.ls_departments)))
            await db.commit()


async def last_state(s):
    result = {}
    async with s.factory() as db:
        for family, (model, _) in FAMILIES.items():
            if family == 'exempt':
                condition = (model.target_type == 'employee') & model.target_id.in_(s.ls_people)
            elif family == 'alert':
                condition = model.id.in_({s.ls_ids['alert']} | s.ls_extra_alert_ids)
            else:
                condition = model.name.startswith(s.ls_prefix + '-')
            rows = (await db.scalars(select(model).where(condition))).all()
            result[model.__tablename__] = {row.id: {c.name: deepcopy(getattr(row, c.name))
                for c in model.__table__.columns} for row in rows}
        rows = (await db.scalars(select(Employee).where(Employee.id.in_(s.ls_people)))).all()
        result['employee'] = {row.id: {c.name: deepcopy(getattr(row, c.name)) for c in Employee.__table__.columns} for row in rows}
    return result


def last_operation(s, operation, *, foreign=False):
    action, family = operation.split('_', 1)
    model, segment = FAMILIES[family]
    root = '/api/v1/attendance/settings/' + segment
    payload = last_payload(s, family, foreign=foreign, create=action == 'create')
    key = None if action == 'create' else s.ls_ids[family + ('_foreign' if foreign else '')]
    path = root if key is None else root + '/' + str(key)
    if action == 'enable':
        return model, key, 'POST', path + '/enable', {}, root, 200
    if action == 'update':
        if family == 'alert':
            payload['alert_time'] = '17:30'
        elif family == 'compliance':
            payload['weekly_warn_hours'] = 40
        elif family == 'comprehensive':
            payload['standard_hours'] = 168
        elif family == 'outing':
            payload['min_minutes'] = 45
    return model, key, 'POST' if action == 'create' else 'PUT', path, payload, root, 201 if action == 'create' else 200


async def last_request(s, client, operation, *, foreign=False):
    _, _, method, path, payload, _, _ = last_operation(s, operation, foreign=foreign)
    response = await client.request(method, path, json=payload)
    if operation == 'create_alert' and response.status_code == 201:
        s.ls_extra_alert_ids.add(response.json()['id'])
    return response


def last_normal_effect(s, operation, response, before, after, *, foreign=False):
    model, key, _, _, payload, _, _ = last_operation(s, operation, foreign=foreign)
    table = model.__tablename__
    action = operation.split('_', 1)[0]
    expected = deepcopy(before)
    if action == 'create':
        key = response.json()['id']
        assert set(after[table]) - set(before[table]) == {key}
        row = after[table][key]
        for field, value in db_values(payload).items():
            assert row[field] == value
        if 'status' in row:
            assert row['status'] == 'active'
        expected[table][key] = row
    else:
        if action == 'enable':
            expected[table][key]['status'] = 'active'
        else:
            expected[table][key].update(db_values(payload))
        expected[table][key]['updated_at'] = after[table][key]['updated_at']
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', CASES)
async def test_last_nine_settings_recheck_access_after_observed_database_wait(last_settings_writer, operation, change):
    s = last_settings_writer
    model, key, _, _, _, _, normal_status = last_operation(s, operation)
    before = await last_state(s)
    holder = s.factory()
    pending = None
    try:
        await holder.begin()
        if operation in ['create_makeup', 'create_period', 'create_outing', 'update_outing']:
            await holder.execute(text("SELECT pg_advisory_xact_lock(hashtext('hrms-attendance-inputs'))"))
            stage = 'sources'
        elif operation == 'create_exempt':
            holder.add(AttendanceExempt(target_type='employee', target_id=s.ls_people[1], reason='另一事务未提交的唯一占用'))
            await holder.flush()
            stage = 'unique_target'
        else:
            await holder.execute(select(model.id).where(model.id == key).with_for_update())
            stage = 'target'
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(last_request(s, s.worker, operation))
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
        after = await last_state(s)
        print(json.dumps(dict(proof='LAST_NINE_SETTINGS_DATABASE_WAIT', operation=operation, stage=stage,
            change=change, status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            last_normal_effect(s, operation, response, before, after)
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
