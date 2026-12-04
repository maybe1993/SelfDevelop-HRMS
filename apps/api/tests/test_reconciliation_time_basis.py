"""考勤管理员对账时，区分夏令时结束时先后发生的两次打卡。"""
from datetime import date, datetime

import pytest
from sqlalchemy import delete

from app.models.attendance import PunchRecord
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Employee
from tests.test_group_timezone_history import accounts, remaining_settings_writer, settings_role, timezone_history


@pytest.mark.asyncio
async def test_compare_repeated_clock_with_original_time_settings(timezone_history):
    s = timezone_history
    day = date(2026, 11, 1)
    source = f'fall-{s.rs_group}'
    first = '2026-11-01T01:30:00-04:00'
    second = '2026-11-01T01:30:00-05:00'
    employee = s.rs_people[0]
    client = await settings_role(s, permissions=['attendance:import'])
    try:
        async with s.factory.begin() as db:
            number = (await db.get(Employee, employee)).employee_no
            history = AttendanceGroupTimezoneHistory(employee_id=employee, group_id=s.rs_group,
                group_name='海外组', timezone='America/New_York', effective_date=day, scope_snapshot={}, created_by=s.uid)
            policy = PunchSourceTimeVersion(source_system=source, time_mode='explicit_offset', created_by_user_id=s.uid)
            db.add_all([history, policy])
            await db.flush()
            db.add(PunchRecord(employee_id=employee, work_date=day, punch_type='punch_in', punch_minute=90,
                source_system=source, external_id='fall', content_hash='a' * 64, occurred_at=datetime.fromisoformat(first),
                source_time_raw=first, source_time_policy_id=policy.id, group_timezone_history_id=history.id,
                source_utc_offset_minutes=-240, local_timezone=history.timezone))
            db.add(PunchSourceTimeVersion(source_system=source, time_mode='beijing', created_by_user_id=s.uid))
        row = dict(employee_no=number, work_date=str(day), external_id='fall', punch_type='punch_in')
        async def compare(**timing):
            resp = await client.post(f'/api/v1/attendance/reconciliation/{day}',
                                     json=dict(source_system=source, records=[dict(row, **timing)]))
            assert resp.status_code == 200, resp.text
            return resp.json()
        assert (await compare(source_time=first))['matched_rows'] == 1
        diff = await compare(source_time=second)
        assert diff['changed_rows'] == 1 and diff['matched_rows'] == 0
        detail = diff['details'][0]
        assert detail['local']['punch_minute'] == detail['external']['punch_minute'] == 90
        assert detail['local']['source_time_raw'] == first and detail['external']['source_time_raw'] == second
        assert detail['local']['occurred_at'] != detail['external']['occurred_at']
        assert (await compare(punch_minute=90))['changed_rows'] == 1
        assert (await compare(source_time=first))['matched_rows'] == 1
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.source_system == source))
            await db.execute(delete(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == source))
