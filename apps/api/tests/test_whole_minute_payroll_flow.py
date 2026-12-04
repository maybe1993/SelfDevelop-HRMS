"""合成工资方案按每分钟一元，核对真实打卡、重算、工资试算与锁定的衔接。"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from app.models.attendance import AttendanceGroup, AttendanceImportBatch, DailyAttendance, PunchRecord
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.payroll import SalaryItem
from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Employee
from tests.test_annual_payroll_api import trial
from tests.test_hs02_sessions import accounts
from tests.test_monthly_salary_rate_segments_flow import statement
from tests.test_payroll_overtime_compensation import payroll_specialist
from tests.test_payroll_transactions import payroll_transactions
from tests.test_punch_time_import import IMPORT, save_mode


@pytest.mark.asyncio
async def test_device_seconds_to_daily_minutes_to_locked_payroll(payroll_transactions):
    s = payroll_transactions
    source = 'minute-' + uuid4().hex[:12]
    day = date(2026, 11, 30)
    group_id = None
    try:
        async with s.factory.begin() as db:
            number = (await db.get(Employee, s.eid)).employee_no
            group = AttendanceGroup(name=source, timezone='America/New_York', status='active',
                                    scope_type='employee', scope_values=f'[{s.eid}]')
            db.add(group)
            await db.flush()
            group_id = group.id
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid, PunchRecord.work_date == day))
            await db.execute(update(SalaryItem).where(SalaryItem.scheme_id == s.schemes[0], SalaryItem.code == 'BASE')
                             .values(formula='actual_minutes', name='合成核对：每分钟一元'))
        await save_mode(s.a, source, 'explicit_offset')
        response = await s.a.post('/api/v1/attendance/settings/group-timezone-effective', json={
            'employee_ids':[s.eid], 'group_id':group_id, 'effective_date':str(day), 'expected_timezone':'America/New_York'})
        assert response.status_code in (200, 201), response.text
        records = [dict(external_id=side, work_date=str(day), employee_no=number, punch_type=side, source_time=stamp)
                   for side, stamp in [('punch_in', '2026-11-30T09:00:10-05:00'),
                                       ('punch_out', '2026-11-30T17:59:50-05:00')]]
        preview = await s.a.post(IMPORT+'/precheck', json=dict(source_system=source, records=records))
        assert preview.status_code == 200 and preview.json()['success_rows'] == 2, preview.text
        saved = await s.a.post(IMPORT+'/punches', json=dict(source_system=source, records=records,
            client_batch_no=source, time_context_token=preview.json()['time_context_token']))
        assert saved.status_code == 200 and saved.json()['success_rows'] == 2, saved.text
        response = await s.a.post('/api/v1/attendance/calculate', json={
            'employee_ids':[s.eid], 'start_date':str(day), 'end_date':str(day)})
        assert response.status_code == 200, response.text
        async with s.factory() as db:
            result = await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                                    DailyAttendance.work_date == day))
            assert (result.standard_minutes, result.actual_minutes, result.workday_ot_minutes) == (480, 479, 0)
        specialist = await payroll_specialist(s)
        calculated = await trial(s, client=specialist)
        assert calculated.status_code == 200, calculated.text
        expected = 29 * 480 + 479
        assert (await statement(s))['lines']['BASE']['amount'] == expected
        url = f'/api/v1/payroll/tasks/{s.tids[0]}/lock'
        locked = await specialist.post(url, json={})
        assert locked.status_code == 200, locked.text
        confirmed = await statement(s)
        assert confirmed['detail']['gross_pay'] == expected and confirmed['tax']
        again = await (await payroll_specialist(s)).post(url, json={})
        assert again.status_code == 200 and again.json()['idempotent']
        assert await statement(s) == confirmed
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.source_system == source))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system == source))
            await db.execute(delete(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == source))
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(AttendanceGroupTimezoneHistory.employee_id == s.eid))
            if group_id is not None:
                await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == group_id))
