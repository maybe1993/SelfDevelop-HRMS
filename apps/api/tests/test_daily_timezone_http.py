"""普通日报服务器入口：真实Cookie/真实设置，来源卡由规范化服务准备。

不冒充导入网页或审批验收；只用独立合成资料，finally按关联顺序清理。
"""
from copy import deepcopy
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import (AttendanceChange, AttendanceGroup, AttendanceShift,
    AttendanceSpecial, DailyAttendance, PunchRecord, ShiftSchedule)
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Department, Employee
from app.services.punch_time import normalize_punch_time
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401


@pytest_asyncio.fixture
async def timezone_daily(accounts):
    s = accounts
    admin, logged = await s.login(is_admin=True)
    assert logged.status_code == 200
    tag = 'DT-' + uuid4().hex[:14]
    ids, group_id, shift_ids, lock_ids = [], None, [], []
    source = tag.lower()
    try:
        async with s.factory.begin() as db:
            department = Department(code=tag, name='日报时区合成部门', level=1, status='active')
            db.add(department)
            await db.flush()
            department_id = department.id
            people = [Employee(employee_no=tag + str(i), name='日报时区合成员工' + str(i),
                department_id=department.id, status='active', hire_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
                for i in range(3)]
            db.add_all(people)
            await db.flush()
            ids = [row.id for row in people]
            group = AttendanceGroup(name=tag, timezone='America/New_York', status='active',
                scope_type='employee', scope_values='[' + str(ids[0]) + ']')
            db.add(group)
            await db.flush()
            group_id = group.id
        changed = await patch_role(admin, s.rid, {'permission_codes': [
            'attendance:read', 'attendance:write', 'attendance:calculate', 'attendance:import'],
            'data_scope_type': 'company'})
        assert changed.status_code == 200, changed.text
        client, logged = await s.login()
        assert logged.status_code == 200 and client.cookies.get('session_id')
        me = (await client.get('/api/v1/auth/me')).json()
        assert not me['is_super'] and 'attendance:calculate' in me['permissions']
        policy = await client.post(f'/api/v1/attendance/import/source-time-settings/{source}/versions',
            json={'time_mode': 'explicit_offset', 'expected_version_id': None})
        assert policy.status_code == 201, policy.text
        policy_id = policy.json()['id']

        async def prepare(day, kind='night', source_times=None, legacy=False):
            registered = await client.post('/api/v1/attendance/settings/group-timezone-effective', json=dict(
                group_id=group_id, employee_ids=[ids[0]], effective_date=str(day),
                expected_timezone='America/New_York'))
            assert registered.status_code == 201, registered.text
            history_id = registered.json()['items'][0]['id']
            body = dict(code=tag + str(len(shift_ids)), name='合成普通班', start_minute=1320,
                        end_minute=360, end_day_offset=1)
            if kind in ('day', 'flexible'): body.update(start_minute=540, end_minute=1080, end_day_offset=0,
                                         break_start_minute=720, break_end_minute=780)
            elif kind == 'clock_change': body.update(start_minute=0, end_minute=480, end_day_offset=0)
            elif kind == 'optional': body.update(start_minute=0, end_minute=480, end_day_offset=0, punch_required=False)
            elif kind == 'rest': body.update(shift_kind='rest', start_minute=0, end_minute=0, end_day_offset=0)
            elif kind == 'night_rest': body.update(break_start_minute=180, break_end_minute=240)
            if kind == 'irregular': body.update(shift_kind='free', start_minute=0, end_minute=480, end_day_offset=0,
                                                 break_start_minute=180, break_end_minute=240)
            if kind == 'flexible': body.update(shift_kind='flexible', flexible_minutes=60)
            created = await client.post('/api/v1/attendance/shifts', json=body)
            assert created.status_code == 201, created.text
            shift_id = created.json()['id']
            shift_ids.append(shift_id)
            assigned = await client.post('/api/v1/attendance/schedule/assign', json={'items': [
                dict(employee_id=eid, work_date=str(day), shift_id=shift_id) for eid in ids]})
            assert assigned.status_code == 200, assigned.text
            async with s.factory.begin() as db:
                version = await db.get(PunchSourceTimeVersion, policy_id)
                history = await db.get(AttendanceGroupTimezoneHistory, history_id)
                for index, (side, raw) in enumerate(source_times or []):
                    normalized = normalize_punch_time(work_date=day, source_time=raw,
                        policy=version, group_timezone=history)
                    fields = normalized.record_fields() if not legacy else {}
                    db.add(PunchRecord(employee_id=ids[0], work_date=day, punch_type=side,
                        punch_minute=normalized.punch_minute, source_system=source,
                        external_id=tag + '-' + str(day) + '-' + str(index), content_hash='e' * 64, **fields))
                for index, eid in enumerate(ids):
                    db.add(DailyAttendance(employee_id=eid, work_date=day, shift_id=shift_id,
                        standard_minutes=480, actual_minutes=(345, 137, 211)[index],
                        late_minutes=9, exceptions='manual_timezone_sentinel'))
            locked = await client.post('/api/v1/attendance/settings/period-locks', json=dict(
                name=tag + '-锁定', employee_ids=[ids[1]], start_date=str(day), end_date=str(day),
                reason='另一位员工已由考勤管理员核对'))
            assert locked.status_code == 201, locked.text
            lock_ids.append(locked.json()['id'])
            return day

        async def run(day):
            return await client.post('/api/v1/attendance/calculate', json=dict(
                employee_ids=ids[:2], start_date=str(day), end_date=str(day), use_schedule=True))

        yield SimpleNamespace(client=client, factory=s.factory, ids=ids, prepare=prepare,
                              run=run, group_id=group_id, policy_id=policy_id)
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(lock_ids)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(lock_ids)))
            for model in (AttendanceChange, DailyAttendance, PunchRecord, AttendanceSpecial, ShiftSchedule):
                await db.execute(delete(model).where(model.employee_id.in_(ids)))
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(
                AttendanceGroupTimezoneHistory.employee_id.in_(ids)))
            await db.execute(delete(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == source))
            if group_id is not None:
                await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == group_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(shift_ids)))
            await db.execute(delete(Employee).where(Employee.id.in_(ids)))
            if 'department_id' in locals():
                await db.execute(delete(Department).where(Department.id == department_id))


async def state(s):
    result = {}
    async with s.factory() as db:
        for model in (DailyAttendance, PunchRecord, ShiftSchedule, AttendanceGroupTimezoneHistory,
                      AttendanceSpecial, AttendanceChange):
            rows = (await db.scalars(select(model).where(model.employee_id.in_(s.ids)).order_by(model.id))).all()
            result[model.__tablename__] = {row.id: deepcopy({column.name: getattr(row, column.name)
                for column in model.__table__.columns}) for row in rows}
        policy = await db.get(PunchSourceTimeVersion, s.policy_id)
        result['policy'] = deepcopy({column.name: getattr(policy, column.name)
                                    for column in policy.__table__.columns})
        group = await db.get(AttendanceGroup, s.group_id)
        result['group'] = deepcopy({column.name: getattr(group, column.name)
                                   for column in group.__table__.columns})
        records = (await db.scalars(select(AttendanceLock).where(
            AttendanceLock.name.like('DT-%')))).all()
        own = [row for row in records if set(row.employee_ids).intersection(s.ids)]
        result['locks'] = {row.id: deepcopy({column.name: getattr(row, column.name)
            for column in row.__table__.columns}) for row in own}
        events = (await db.scalars(select(AttendanceLockEvent).where(
            AttendanceLockEvent.lock_id.in_([row.id for row in own])))).all()
        result['lock_events'] = {row.id: deepcopy({column.name: getattr(row, column.name)
            for column in row.__table__.columns}) for row in events}
    return result


CASES = [
    (date(2026, 11, 1), 'irregular', [('punch_in', '2026-11-01T01:30:00-04:00'),
         ('punch_out', '2026-11-01T01:30:00-05:00'), ('punch_in', '2026-11-01T02:30:10-05:00'),
         ('punch_out', '2026-11-01T05:30:50-05:00'), ('punch_in', '2026-11-01T06:00:00-05:00')], 420, 180, True),
    (date(2026, 7, 15), 'flexible', [('punch_in', '2026-07-15T10:30:00-04:00'),
                                   ('punch_out', '2026-07-15T19:30:00-04:00')], 480, 480, False),
    (date(2026, 3, 8), 'optional', [], 480, 420, False),
    (date(2026, 11, 1), 'optional', [], 480, 540, False),
    (date(2026, 7, 15), 'day', [('punch_in', '2026-07-15T09:00:10-04:00'),
                              ('punch_out', '2026-07-15T17:59:50-04:00')], 480, 479, False),
    (date(2026, 3, 7), 'night', [('punch_in', '2026-03-07T22:00:00-05:00'),
                              ('punch_out', '2026-03-08T06:00:00-04:00')], 480, 420, False),
    (date(2026, 10, 31), 'night', [('punch_in', '2026-10-31T22:00:00-04:00'),
                                ('punch_out', '2026-11-01T06:00:00-05:00')], 480, 540, False),
    (date(2026, 7, 15), 'day', [('punch_in', '2026-07-15T08:00:00-04:00'),
                              ('punch_out', '2026-07-15T19:00:00-04:00')], 480, 480, False),
    (date(2026, 3, 7), 'night_rest', [('punch_in', '2026-03-07T22:00:00-05:00'),
                                   ('punch_out', '2026-03-08T06:00:00-04:00')], 420, 360, False),
    (date(2026, 7, 15), 'night', [('punch_out', '2026-07-16T06:00:00-04:00')], 480, 0, True),
    (date(2026, 7, 15), 'night', [], 480, 0, True),
    (date(2026, 7, 15), 'rest', [], 0, 0, False),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('day,kind,punches,standard,actual,missing', CASES)
async def test_real_daily_route_registered_timezone_and_locked_other_person(timezone_daily, day, kind, punches, standard, actual, missing):
    s = timezone_daily
    await s.prepare(day, kind, punches)
    before = await state(s)
    for _ in range(2):
        response = await s.run(day)
        assert response.status_code == 200, response.text
        assert response.json()['computed_days'] == 1
        assert [item['employee_id'] for item in response.json()['skipped_locked_employees']] == [s.ids[1]]
        after = await state(s)
        for table in set(before) - {'daily_attendance'}:
            assert after[table] == before[table]
        for key, row in before['daily_attendance'].items():
            if row['employee_id'] != s.ids[0]:
                assert after['daily_attendance'][key] == row
        row, = [row for row in after['daily_attendance'].values() if row['employee_id'] == s.ids[0]]
        assert (row['standard_minutes'], row['actual_minutes'], row['is_missing_punch']) == (standard, actual, missing)
        assert not row['is_absent']
        assert row['workday_ot_minutes'] == row['restday_ot_minutes'] == row['holiday_ot_minutes'] == 0
        assert row['normal_time_basis']['local_timezone'] == 'America/New_York'
        if kind == 'flexible':
            assert row['late_minutes'] == 30 and row['early_leave_minutes'] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', ['mixed_legacy', 'public'])
async def test_unready_timezone_batch_preserves_all_original_rows(timezone_daily, bad):
    s = timezone_daily
    day = date(2026, 7, 15)
    punches = [('punch_in', '2026-07-15T22:00:00-04:00'),
               ('punch_out', '2026-07-16T06:00:00-04:00')]
    await s.prepare(day, 'night', punches, legacy=(bad == 'mixed_legacy'))
    if bad == 'public':
        # 仅为未接入组合准备原始专项，不构造可信审批，不计算任何批准覆盖。
        async with s.factory.begin() as db:
            db.add(AttendanceSpecial(employee_id=s.ids[0], special_type='outing', start_date=day,
                end_date=day, start_minute=1320, end_minute=1380, status='approved', reason='合成旧单待核对'))
    before = await state(s)
    response = await s.run(day)
    assert response.status_code == 404, response.text
    assert '待核对' in response.json()['message']
    assert await state(s) == before
