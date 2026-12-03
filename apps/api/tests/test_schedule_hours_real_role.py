"""排班工时上限的真实登录、独立请求事务和数据库回读。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import AttendancePeriod, AttendanceShift, ShiftSchedule
from app.models.schedule_period import SchedulePeriodEvent, SchedulePeriodVersion
from app.models.schedule_week import ScheduleWeekEvent, ScheduleWeekVersion
from app.services.schedule_week_rules import monday
from tests.test_schedule_change_approval import accounts, change, contract_directory_reads, ok, schedule_request_db


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['weekly', 'period'])
async def test_only_verifiable_reductions_can_save_above_the_limit(schedule_request_db, kind):
    s = schedule_request_db
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200
    assert reader.cookies.get('session_id') != s.writer.cookies.get('session_id')
    assert (await s.writer.get('/api/v1/auth/me')).json()['is_super'] is False
    employee_ids = [s.eid, s.cd_people[1]] if kind == 'weekly' else [s.eid]
    for employee_id in employee_ids:
        ok(await s.a.post(f'/api/v1/hr/employees/{employee_id}/lifecycle', json={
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

    last_day = end + timedelta(days=7) if kind == 'weekly' else end

    async def schedule_rows():
        async with s.factory() as db:
            saved = (await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(employee_ids),
                ShiftSchedule.work_date.between(start, last_day)).order_by(
                    ShiftSchedule.employee_id, ShiftSchedule.work_date))).all()
            return [(row.id, row.work_date, row.shift_id, row.source, row.updated_at) for row in saved]

    def item(day, shift_id, employee_id=s.eid):
        return {'employee_id': employee_id, 'work_date': str(day), 'shift_id': shift_id}

    async def version_action(action, expected=0):
        return ok(await s.a.post(f'{versions}/{version_id}/action', json={
            'action': action, 'expected_event_id': expected, 'reason': '隔离调整工时上限',
        }))

    async def read_warnings():
        result = ok(await reader.get(f'{schedule}/{kind}-warnings', params={
            'start_date': str(start), 'end_date': str(start), 'employee_id': s.eid,
        }))
        return result['items']

    def rejected(response):
        assert response.status_code == 409 and response.json()['code'] == 'SCHEDULE_HOURS_LIMIT'

    try:
        field = 'weekly_warn_hours' if kind == 'weekly' else 'period_warn_hours'
        body = {'scope_type': 'employee', 'scope_values': employee_ids, 'approval_enabled': True,
                'name': code, field: 8}
        # 使用同一规则原件，随既有调班合成员工一起清理。
        ok(await s.a.put(f'{base}/compliances/{s.source}', json=body))
        proof = ok(await s.a.get(f'{versions}/sources/{s.source}'))
        settings = {'source_id': s.source, 'expected_digest': proof['digest'],
                    'employee_ids': employee_ids, 'start_date': str(start), 'end_date': str(last_day),
                    'limit_action': 'block'}
        if kind == 'period':
            period_id = ok(await s.a.post(f'{base}/periods', json={
                'name': code, 'start_day': 26, 'end_day': 56, 'cross_month': True,
                'scope_type': 'department', 'scope_values': [s.cd_departments[0]],
            }), 201)['id']
            proof = ok(await s.a.get(f'{versions}/periods/{period_id}'))
            settings.update(period_id=period_id, expected_period_digest=proof['digest'])
        version_id = ok(await s.a.post(versions, json=settings), 201)['id']
        activated = await version_action('enabled')
        ok(await s.writer.post(f'{schedule}/assign', json={'items': [item(start, sid)]}))
        before = await schedule_rows()
        assert len(before) == 1 and before[0][1:4] == (start, sid, 'manual')
        rejected(await s.writer.post(f'{schedule}/assign', json={
            'items': [item(end, sid), item(start + timedelta(days=1), rest)],
        }))
        assert await schedule_rows() == before
        rejected(await s.writer.post(f'{schedule}/cycle', json={
            'employee_ids': [s.eid], 'anchor_date': str(end), 'end_date': str(end), 'pattern': [sid],
        }))
        assert await schedule_rows() == before
        rejected(await s.writer.put(f'/api/v1/attendance/shifts/{sid}', json={
            **shift, 'break_end_minute': None, 'break_start_minute': None,
        }))
        assert await schedule_rows() == before
        async with s.factory() as db:
            saved_shift = await db.get(AttendanceShift, sid)
            assert (saved_shift.break_start_minute, saved_shift.break_end_minute) == (720, 780)
        [row] = await read_warnings()
        assert row['known_minutes'] == 480 and row['missing_days'] == (end - start).days

        stopped = await version_action('stopped', activated['event_id'])
        days = [start + timedelta(days=offset) for offset in range(5)]
        ok(await s.writer.post(f'{schedule}/assign', json={'items': [item(day, sid) for day in days]}))
        activated = await version_action('enabled', stopped['event_id'])
        before = await schedule_rows()
        rejected(await s.writer.post(f'{schedule}/assign', json={'items': [item(days[0], sid)]}))
        assert await schedule_rows() == before
        if kind == 'weekly':
            next_week = end + timedelta(days=1)
            for shifted_start, employee_id in [(next_week, s.eid), (start, employee_ids[1])]:
                rejected(await s.writer.post(f'{schedule}/assign', json={'items': [
                    item(days[0], rest), item(shifted_start, sid, employee_id),
                    item(shifted_start + timedelta(days=1), sid, employee_id),
                ]}))
                assert await schedule_rows() == before

        shorter = ok(await s.writer.put(f'/api/v1/attendance/shifts/{sid}', json={
            **shift, 'break_end_minute': 840,
        }))
        [warning] = shorter['schedule_warning_check']['items']
        assert warning['known_minutes'] == 2100 and '仍超出 27 小时' in warning['message']
        manual = ok(await s.writer.post(f'{schedule}/assign', json={'items': [item(days[0], rest)]}))
        assert '仍超出 20 小时' in manual['message']
        cycle = ok(await s.writer.post(f'{schedule}/cycle', json={
            'employee_ids': [s.eid], 'anchor_date': str(days[1]), 'end_date': str(days[1]), 'pattern': [rest],
        }))
        assert '仍超出 13 小时' in cycle['message']
        cleared = ok(await s.writer.delete(schedule, params={
            'employee_id': s.eid, 'start_date': str(days[2]), 'end_date': str(days[2]),
        }))
        assert cleared['deleted'] == 1 and '仍超出 6 小时' in cleared['message']
        [row] = await read_warnings()
        assert row['known_minutes'] == 840 and '仍超出 6 小时' in row['message']

        stopped = await version_action('stopped', activated['event_id'])
        ok(await s.writer.post(f'{schedule}/assign', json={'items': [
            item(days[2], sid), item(days[1], s.new),
        ]}))
        await version_action('enabled', stopped['event_id'])
        before = await schedule_rows()
        # 降低已核对工时后仍超限，且原跨夜班无归属时，不能推定为可核对的减少。
        rejected(await s.writer.post(f'{schedule}/assign', json={'items': [item(days[2], rest)]}))
        assert await schedule_rows() == before
        # 即使移除跨夜班使新安排可核对，旧基数仍不可信。
        rejected(await s.writer.post(f'{schedule}/assign', json={'items': [
            item(days[1], rest), item(days[2], rest),
        ]}))
        assert await schedule_rows() == before
        print(f'SCHEDULE_HOURS_REAL_REDUCTION {kind} scoped_before_after=true preserves_rejected_rows=true')
    finally:
        async with s.factory() as db:
            if version_id is not None:
                await db.execute(delete(event_model).where(event_model.version_id == version_id))
                await db.execute(delete(version_model).where(version_model.id == version_id))
            if period_id is not None:
                await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == period_id))
            await db.commit()
