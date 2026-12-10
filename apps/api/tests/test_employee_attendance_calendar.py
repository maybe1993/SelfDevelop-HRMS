from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.core.session import invalidate_sessions_for_users
from app.models.approval import FlowInstance, FlowNodeInstance
from app.models.attendance import AttendanceGroup, AttendanceSpecial, LeaveRecord, PunchRecord
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.system import User, UserRole
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_personnel_field_visibility import personnel_state  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_calendar_shows_own_effective_records_with_month_boundaries(personnel_state):
    s = personnel_state
    day = date(2028, 2, 29)
    next_day = date(2028, 3, 1)
    period = dict(period='2028-02', employee_id=s.other_eid)
    path = '/api/v1/my/attendance/calendar'
    base = dict(start_date=day, end_date=next_day, start_minute=1320, end_minute=120)
    people = [s.eid, s.other_eid]
    try:
        async with s.factory.begin() as db:
            for eid in people:
                for status in ['approved', 'cancelled']:
                    db.add(LeaveRecord(employee_id=eid, leave_type='personal', status=status, **base))
                    db.add(AttendanceSpecial(employee_id=eid, special_type='overtime', status=status, **base))
                for side, minute, revoked in [('punch_in', 1260, None), ('punch_out', 1560, None),
                                              ('punch_out', 1580, {'cancelled': True})]:
                    db.add(PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                                       source_system='manual', external_id=uuid4().hex, content_hash='b'*64,
                                       makeup_revocation=revoked))
        reader = await role_login(s, ['portal:access'], {})
        res = await reader.get(path, params=period)
        assert res.status_code == 200
        data = res.json()
        interval = dict(start_date=str(day), end_date=str(next_day), start_minute=1320, end_minute=120)
        assert data == {'period':'2028-02', 'punches':[
            dict(work_date=str(day), punch_type='punch_in', punch_minute=1260),
            dict(work_date=str(day), punch_type='punch_out', punch_minute=1560)],
            'leave':[interval], 'overtime':[interval]}
        march = (await reader.get(path, params={'period':'2028-03'})).json()
        assert march['punches'] == [] and march['overtime'] == march['leave'] == [interval]
        for invalid in ['2028-00', '2028-13', '0000-01']:
            assert (await reader.get(path, params={'period':invalid})).status_code == 422
        manager = await role_login(s, ['attendance:read'], {})
        assert (await manager.get(path, params=period)).status_code == 403
    finally:
        async with s.factory.begin() as db:
            for model in (LeaveRecord, AttendanceSpecial, PunchRecord):
                await db.execute(delete(model).where(model.employee_id.in_(people)))


@pytest.mark.asyncio
async def test_makeup_time_options_use_employee_history_and_require_portal_access(personnel_state):
    s = personnel_state
    model = AttendanceGroupTimezoneHistory
    people = (s.eid, s.other_eid)
    day = date(2026, 11, 1)
    name = '合成补卡分组' + uuid4().hex[:8]
    username = 'makeup-options-' + uuid4().hex
    endpoint = '/api/v1/my/makeup-time-options'
    params = dict(work_date=day.isoformat(), actual_date=day.isoformat(), time='01:30')
    repeated = dict(timezone='America/New_York', status='repeated', options=[
        {'value': 'first', 'local_time': '2026-11-01T01:30-04:00'},
        {'value': 'second', 'local_time': '2026-11-01T01:30-05:00'},
    ])

    async with s.factory.begin() as db:
        group = AttendanceGroup(name=name, timezone='Asia/Shanghai', scope_type='employee',
                                scope_values=f'[{s.eid}, {s.other_eid}]')
        other = User(username=username, password_hash=hash_password(s.password), status='active',
                     must_change_password=False, employee_id=s.other_eid)
        db.add_all([group, other])
        await db.flush()
        group_id, other_id = group.id, other.id
        db.add(UserRole(user_id=other_id, role_id=s.rid))
        for employee_id, timezone in zip(people, ('America/New_York', 'Asia/Shanghai')):
            db.add(model(employee_id=employee_id, group_id=group_id, group_name=name, timezone=timezone,
                         effective_date=day, scope_snapshot={'employee_id': employee_id}, created_by=s.aid))
        db.add(PunchRecord(employee_id=s.eid, work_date=day, punch_type='punch_in', punch_minute=90,
                           source_system='manual', external_id=uuid4().hex, content_hash='c' * 64))

    async def records():
        # 新会话读取两名员工的时区、打卡、申请和待办。
        applicants = (s.uid, other_id)
        queries = (
            select(model.__table__).where(model.employee_id.in_(people)).order_by(model.id),
            select(PunchRecord.__table__).where(PunchRecord.employee_id.in_(people)).order_by(PunchRecord.id),
            select(FlowInstance.__table__).where(FlowInstance.applicant_id.in_(applicants)).order_by(FlowInstance.id),
            select(FlowNodeInstance.__table__).join(FlowInstance).where(
                FlowInstance.applicant_id.in_(applicants) | FlowNodeInstance.assignee_id.in_(applicants),
            ).order_by(FlowNodeInstance.id),
        )
        async with s.factory() as db:
            return [list((await db.execute(query)).mappings()) for query in queries]

    try:
        before = await records()
        assert len(before[0]) == 2 and len(before[1]) == 1
        assert before[2:] == [[], []]
        employee = await role_login(s, ['portal:access'], {})
        me = (await employee.get('/api/v1/auth/me')).json()
        assert me['employee_id'] == s.eid and set(me['permissions']) == {'portal:access'}
        result = await employee.get(endpoint, params=params)
        assert result.status_code == 200 and result.json() == repeated

        second = s.client()
        login = await second.post('/api/v1/auth/login', json={'username': username, 'password': s.password})
        assert login.status_code == 200 and second.cookies.get('session_id')
        me = (await second.get('/api/v1/auth/me')).json()
        assert not me['is_super'] and me['employee_id'] == s.other_eid
        assert set(me['permissions']) == {'portal:access'}
        result = await second.get(endpoint, params=params)
        assert result.status_code == 200
        assert result.json() == dict(timezone='Asia/Shanghai', status='unique', options=[])

        reader = await role_login(s, ['attendance:read'], {})
        me = (await reader.get('/api/v1/auth/me')).json()
        assert me['employee_id'] == s.eid and set(me['permissions']) == {'attendance:read'}
        denied = await reader.get(endpoint, params=params)
        assert denied.status_code == 403 and denied.json()['permission'] == 'portal:access'
        assert await records() == before

        independent = await role_login(s, ['portal:access'], {})
        assert independent.cookies['session_id'] != employee.cookies['session_id']
        readback = await independent.get(endpoint, params=params)
        assert readback.status_code == 200 and readback.json() == repeated
        assert await records() == before
    finally:
        await invalidate_sessions_for_users(s.redis, [other_id])
        async with s.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id.in_(people)))
            await db.execute(delete(model).where(model.group_id == group_id))
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == group_id))
            await db.execute(delete(UserRole).where(UserRole.user_id == other_id))
            await db.execute(delete(User).where(User.id == other_id))
