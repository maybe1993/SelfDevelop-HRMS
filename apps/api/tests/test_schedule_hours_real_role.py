"""排班工时上限的真实登录、独立请求事务和数据库回读。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.core.db import get_session
from app.main import app
from app.models.attendance import AttendancePeriod, AttendanceShift, ShiftSchedule
from app.models.schedule_period import SchedulePeriodEvent, SchedulePeriodVersion
from app.models.schedule_week import ScheduleWeekEvent, ScheduleWeekVersion
from app.services.schedule_week_rules import monday
from tests.test_schedule_change_approval import accounts, change, contract_directory_reads, ok


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['weekly', 'period'])
async def test_rejected_assignments_leave_batches_and_shift_unchanged(change, monkeypatch, kind):
    s = change
    # 保留真实登录 Cookie，后续请求用应用默认依赖分别建立、提交或回滚事务。
    monkeypatch.delitem(app.dependency_overrides, get_session)
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200
    assert reader.cookies.get('session_id') != s.writer.cookies.get('session_id')
    assert (await s.writer.get('/api/v1/auth/me')).json()['is_super'] is False
    ok(await s.a.post(f'/api/v1/hr/employees/{s.eid}/lifecycle', json={
        'action': 'confirm', 'effective_date': (date.today() - timedelta(days=1)).isoformat(),
    }))
    base = '/api/v1/attendance/settings'
    schedule = '/api/v1/attendance/schedule'
    versions = f'{base}/{kind}-warning-versions'
    day = monday(date.today() + timedelta(days=35))
    start = day if kind == 'weekly' else day.replace(day=1) + timedelta(days=25)
    end = start + timedelta(days=6) if kind == 'weekly' else (start + timedelta(days=7)).replace(day=25)
    period_id = version_id = None
    version_model, event_model = ((ScheduleWeekVersion, ScheduleWeekEvent) if kind == 'weekly'
                                  else (SchedulePeriodVersion, SchedulePeriodEvent))
    code = uuid4().hex[:12]
    shift = {'code': code, 'name': '隔离八小时班', 'start_minute': 540, 'end_minute': 1080,
             'break_start_minute': 720, 'break_end_minute': 780}
    sid = ok(await s.a.post('/api/v1/attendance/shifts', json=shift), 201)['id']
    s.shift_ids.append(sid)
    rest = ok(await s.a.post('/api/v1/attendance/shifts', json={
        'code': code + 'R', 'name': '隔离休息班', 'shift_kind': 'rest', 'start_minute': 0, 'end_minute': 0,
    }), 201)['id']
    s.shift_ids.append(rest)

    async def rows():
        async with s.factory() as db:
            saved = (await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                ShiftSchedule.work_date.between(start, end)).order_by(ShiftSchedule.work_date))).all()
            return [(row.id, row.work_date, row.shift_id, row.source, row.updated_at) for row in saved]

    def item(day, shift_id):
        return {'employee_id': s.eid, 'work_date': str(day), 'shift_id': shift_id}

    def rejected(response):
        assert response.status_code == 409 and response.json()['code'] == 'SCHEDULE_HOURS_LIMIT'

    try:
        field = 'weekly_warn_hours' if kind == 'weekly' else 'period_warn_hours'
        body = {'scope_type': 'employee', 'scope_values': [s.eid], 'approval_enabled': True,
                'name': code, field: 8}
        # 使用同一规则原件，随既有调班合成员工一起清理。
        ok(await s.a.put(f'{base}/compliances/{s.source}', json=body))
        proof = ok(await s.a.get(f'{versions}/sources/{s.source}'))
        settings = {'source_id': s.source, 'expected_digest': proof['digest'],
                    'employee_ids': [s.eid], 'start_date': str(start), 'end_date': str(end),
                    'limit_action': 'block'}
        if kind == 'period':
            period_id = ok(await s.a.post(f'{base}/periods', json={
                'name': code, 'start_day': 26, 'end_day': 56, 'cross_month': True,
                'scope_type': 'department', 'scope_values': [s.cd_departments[0]],
            }), 201)['id']
            proof = ok(await s.a.get(f'{versions}/periods/{period_id}'))
            settings.update(period_id=period_id, expected_period_digest=proof['digest'])
        version_id = ok(await s.a.post(versions, json=settings), 201)['id']
        ok(await s.a.post(f'{versions}/{version_id}/action', json={
            'action': 'enabled', 'expected_event_id': 0, 'reason': '隔离启用工时上限',
        }))
        ok(await s.writer.post(f'{schedule}/assign', json={'items': [item(start, sid)]}))
        before = await rows()
        assert len(before) == 1 and before[0][1:4] == (start, sid, 'manual')
        rejected(await s.writer.post(f'{schedule}/assign', json={
            'items': [item(end, sid), item(start + timedelta(days=1), rest)],
        }))
        assert await rows() == before
        rejected(await s.writer.post(f'{schedule}/cycle', json={
            'employee_ids': [s.eid], 'anchor_date': str(end), 'end_date': str(end), 'pattern': [sid],
        }))
        assert await rows() == before
        rejected(await s.writer.put(f'/api/v1/attendance/shifts/{sid}', json={
            **shift, 'break_end_minute': None, 'break_start_minute': None,
        }))
        assert await rows() == before
        async with s.factory() as db:
            saved_shift = await db.get(AttendanceShift, sid)
            assert (saved_shift.break_start_minute, saved_shift.break_end_minute) == (720, 780)
        result = ok(await reader.get(f'{schedule}/{kind}-warnings', params={
            'start_date': str(start), 'end_date': str(start), 'employee_id': s.eid,
        }))
        [row] = result['items']
        assert row['known_minutes'] == 480 and row['missing_days'] == (end - start).days
        print(f'SCHEDULE_HOURS_REAL_ROLLBACK {kind} 3x409 readback=480')
    finally:
        async with s.factory() as db:
            if version_id is not None:
                await db.execute(delete(event_model).where(event_model.version_id == version_id))
                await db.execute(delete(version_model).where(version_model.id == version_id))
            if period_id is not None:
                await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == period_id))
            await db.commit()
