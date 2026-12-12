"""用同一非自然月的合成排班验证薪资方案的四种计薪天数。"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from app.models.attendance import HolidayCalendar, PunchRecord, ShiftSchedule, WorkCalendar
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollTask, SalaryScheme
from tests.rbac_client import patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_attendance_period_flow import amounts, assign, lock, period_case  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions, read_state  # noqa: F401


ROOT = '/api/v1'
MONTH, FIRST, LAST = '2026-11', '2026-10-26', '2026-11-25'
REST, HOLIDAY, MAKEUP = date(2026, 11, 2), date(2026, 11, 4), date(2026, 11, 7)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode,days,gross', [
    ('fixed_21_75', '21.75', '10000.00'),
    ('calendar_days', '31', '7016.10'),
    ('workdays', '29', '7500.00'),
    ('scheduled_days', '30', '7250.00'),
])
async def test_pay_definition_uses_employee_attendance_window(period_case, mode, days, gross):
    s, period_id = period_case
    async with s.factory.begin() as db:
        rest_id = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date == date(2026, 11, 27)))
        await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid, PunchRecord.work_date == REST))
        await db.execute(update(SalaryProfile).where(SalaryProfile.employee_id == s.eid).values(monthly_salary=21750))
    result = await s.a.post(f'{ROOT}/attendance/schedule/assign', json={'items': [
        {'employee_id': s.eid, 'work_date': REST.isoformat(), 'shift_id': rest_id}]})
    assert result.status_code == 200, result.text
    result = await assign(s, period_id, MONTH, FIRST, LAST)
    assert result.status_code == 200, result.text

    scheme_id = calendar_id = None
    original_holidays = None
    maintained = {HOLIDAY: 'holiday', MAKEUP: 'workday'}
    try:
        options = {} if mode == 'fixed_21_75' else {'day_count_mode': mode}
        if mode == 'workdays':
            async with s.factory() as db:
                old = (await db.scalars(select(HolidayCalendar).where(HolidayCalendar.holiday_date.in_(maintained)))).all()
                original_holidays = {row.holiday_date: (row.kind, row.name, row.year) for row in old}
            result = await s.a.post(f'{ROOT}/attendance/holidays', json={'items': [
                {'holiday_date': day.isoformat(), 'kind': kind, 'name': '合成日历标记'}
                for day, kind in maintained.items()]})
            assert result.status_code == 200, result.text
            calendar = dict(name='计薪日历' + uuid4().hex, rest_kind='none', special_dates=[
                {'date': MAKEUP.isoformat(), 'to_rest': True}, {'date': '2026-11-08', 'to_rest': True}])
            calendar_path = f'{ROOT}/attendance/settings/calendars'
            result = await s.a.post(calendar_path, json=calendar)
            assert result.status_code == 201, result.text
            calendar_id = result.json()['id']
            options['work_calendar_id'] = calendar_id
            reader = await role_login(s, ['payroll:write'], {})
            path = f'{ROOT}/payroll/scheme-work-calendars'
            assert (await reader.get(path)).status_code == 403
            reader = await role_login(s, ['payroll:write'], {'payroll:view_amount': {'payroll': 'visible'}})
            calendars = await reader.get(path)
            assert calendars.status_code == 200, calendars.text
            assert {'id': calendar_id, 'name': calendar['name']} in calendars.json()

        result = await s.a.post(f'{ROOT}/attendance/calculate', json={
            'employee_ids': [s.eid], 'start_date': FIRST, 'end_date': LAST})
        assert result.status_code == 200, result.text
        result = await s.a.post(f'{ROOT}/payroll/schemes', json=dict(
            code=uuid4().hex, name='合成工资天数', effective_from='2026-10-01', **options))
        assert result.status_code == 201, result.text
        scheme = result.json()
        scheme_id = scheme['id']
        assert scheme['day_count_mode'] == mode
        scheme_path = f'{ROOT}/payroll/schemes/{scheme_id}'
        result = await s.a.post(scheme_path + '/items', json={
            'code': 'BASE', 'name': '折算日薪十天', 'formula': 'daily_rate * 10', 'item_type': 'income'})
        assert result.status_code == 201, result.text
        result = await s.a.post(scheme_path + '/publish', json={})
        assert result.status_code == 200, result.text
        result = await s.a.post(f'{ROOT}/payroll/calculate', json={
            'period': MONTH, 'scheme_id': scheme_id, 'employee_ids': [s.eid]})
        assert result.status_code == 200, result.text
        task_id = result.json()['task_id']
        s.tids.append(task_id)
        draft = await amounts(s, task_id)
        assert draft['lines']['BASE'] == draft['gross'] == Decimal(gross)
        assert (draft['window']['pay_month'], draft['window']['start_date'], draft['window']['end_date']) == (MONTH, FIRST, LAST)
        basis = draft['rates'].get('day_count_basis')
        expected = dict(mode=mode, days=days, start_date=FIRST, end_date=LAST)
        assert {key: basis[key] for key in expected} == expected
        if mode == 'scheduled_days':
            assert {row['date']: row['shift_kind'] for row in basis['schedule_basis']}[REST.isoformat()] == 'rest'
        if mode == 'workdays':
            daily = {row['date']: (row['kind'], row['source']) for row in basis['calendar_basis']['days']}
            assert basis['calendar_basis']['calendar_id'] == calendar_id
            assert daily[HOLIDAY.isoformat()] == ('holiday', 'maintained')
            assert daily[MAKEUP.isoformat()] == ('work', 'maintained')
            before = await read_state(s)
            calendar['special_dates'].append({'date': '2026-11-11', 'to_rest': True})
            changed = await s.a.put(f'{calendar_path}/{calendar_id}', json=calendar)
            assert changed.status_code == 200, changed.text
            rejected = await lock(s, task_id)
            assert rejected.status_code == 409 and '折算天数' in rejected.json()['message']
            assert await read_state(s) == before and await amounts(s, task_id) == draft
        else:
            locked = await lock(s, task_id)
            assert locked.status_code == 200, locked.text
            assert (await amounts(s, task_id))['gross'] == draft['gross']
        if mode == 'calendar_days':
            issued = await s.a.post(f'{ROOT}/payroll/tasks/{task_id}/issue-payslips', json={})
            assert issued.status_code == 200, issued.text
            assert (await patch_user(s.a, s.uid, {'employee_id': s.eid})).status_code == 200
            try:
                employee = await role_login(s, ['portal:access'], {})
                slips = await employee.get(f'{ROOT}/payroll/my/payslips')
                assert slips.status_code == 200, slips.text
                slip, = slips.json()
                assert slip['salary_rate_explanation']['day_count'] == expected
            finally:
                assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200
    finally:
        async with s.factory.begin() as db:
            if scheme_id is not None:
                await db.execute(delete(PayrollTask).where(PayrollTask.scheme_id == scheme_id))
                await db.execute(delete(SalaryScheme).where(SalaryScheme.id == scheme_id))
            if calendar_id is not None:
                await db.execute(delete(WorkCalendar).where(WorkCalendar.id == calendar_id))
            if original_holidays is not None:
                for day in maintained:
                    if day in original_holidays:
                        kind, name, year = original_holidays[day]
                        await db.execute(update(HolidayCalendar).where(HolidayCalendar.holiday_date == day)
                                         .values(kind=kind, name=name, year=year))
                    else:
                        await db.execute(delete(HolidayCalendar).where(HolidayCalendar.holiday_date == day))


@pytest.mark.asyncio
async def test_pay_g22_actual_22_shifts_and_fixed_divisor_on_same_attendance(period_case):
    """同一跨月期间 22 个工作班。两方案各自试算，锁定排班天数方案，保留固定方案草稿。"""
    s, period_id = period_case
    rests = [date(2026, 11, n) for n in range(2, 11)]
    async with s.factory.begin() as db:
        rest_id = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date == date(2026, 11, 27)))
        await db.execute(delete(PunchRecord).where(
            PunchRecord.employee_id == s.eid, PunchRecord.work_date.in_(rests)))
        await db.execute(update(SalaryProfile).where(SalaryProfile.employee_id == s.eid).values(monthly_salary=21750))
    changed = await s.a.post(f'{ROOT}/attendance/schedule/assign', json={'items': [
        {'employee_id': s.eid, 'work_date': day.isoformat(), 'shift_id': rest_id} for day in rests]})
    assert changed.status_code == 200
    assert (await assign(s, period_id, MONTH, FIRST, LAST)).status_code == 200
    updated = await s.a.post(f'{ROOT}/attendance/calculate', json={
        'employee_ids': [s.eid], 'start_date': FIRST, 'end_date': LAST})
    assert updated.status_code == 200 and updated.json()['computed_days'] == 31

    worker = await role_login(s, ['payroll:read', 'payroll:write', 'payroll:calculate', 'payroll:lock'],
                              {'payroll:view_amount': {'payroll': 'visible'}})
    # 10 月 26 日和 11 月 16 日各延时一小时。11 月 26 日和 30 日属于下一期。
    from app.models.attendance import DailyAttendance
    async with s.factory() as db:
        overtime = await db.execute(select(DailyAttendance.work_date, DailyAttendance.workday_ot_minutes).where(
            DailyAttendance.employee_id == s.eid, DailyAttendance.workday_ot_minutes > 0,
            DailyAttendance.work_date.between(date.fromisoformat(FIRST), date.fromisoformat(LAST))))
        assert dict(overtime.all()) == {date(2026, 10, 26): 60, date(2026, 11, 16): 60}
    snapshots = {}
    for mode, days, daily, hourly, ot in (
        ('fixed_21_75', '21.75', '1000', '125', '375.00'),
        ('scheduled_days', '22', '988.64', '123.58', '370.74'),
    ):
        created = await worker.post(f'{ROOT}/payroll/schemes', json={
            'code': uuid4().hex, 'name': f'演示折算{days}', 'effective_from': '2026-10-01', 'day_count_mode': mode})
        assert created.status_code == 201, created.text
        sid = created.json()['id']
        s.schemes.append(sid)
        path = f'{ROOT}/payroll/schemes/{sid}'
        for code, name, formula, kind in (
            ('MONTH', '月薪', 'base_salary', 'income'),
            ('DAILY', '日薪对照', 'daily_rate', 'statistical'),
            ('HOURLY', '时薪对照', 'hourly_rate', 'statistical'),
            ('EXTRA', '工作日加班费', 'workday_ot_pay', 'income'),
            ('SIHF', '个人缴费', 'si_employee + hf_employee', 'deduction'),
        ):
            added = await worker.post(path + '/items', json={
                'code': code, 'name': name, 'formula': formula, 'item_type': kind})
            assert added.status_code == 201, added.text
        assert (await worker.post(path + '/publish', json={})).status_code == 200
        result = await worker.post(f'{ROOT}/payroll/calculate', json={
            'period': MONTH, 'scheme_id': sid, 'employee_ids': [s.eid]})
        assert result.status_code == 200, result.text
        task = result.json()['task_id']
        draft = await amounts(s, task)
        assert draft['lines'] == dict(MONTH=21750, DAILY=Decimal(daily), HOURLY=Decimal(hourly),
                                      EXTRA=Decimal(ot), SIHF=600)
        assert draft['gross'] == 21750 + Decimal(ot)
        basis = draft['rates']['day_count_basis']
        assert (basis['mode'], basis['days'], basis['start_date'], basis['end_date']) == (mode, days, FIRST, LAST)
        snapshots[mode] = (task, draft)

    task, _ = snapshots['scheduled_days']
    locked = await worker.post(f'{ROOT}/payroll/tasks/{task}/lock', json={})
    assert locked.status_code == 200, locked.text
    reader, login = await s.login()
    assert login.status_code == 200 and reader.cookies['session_id'] != worker.cookies['session_id']
    for mode, (task, draft) in snapshots.items():
        state = await reader.get(f'{ROOT}/payroll/tasks/{task}/details')
        assert state.status_code == 200
        [row] = state.json()['items']
        assert row['status'] == ('locked' if mode == 'scheduled_days' else 'draft')
        assert Decimal(row['gross_pay']) == draft['gross']
        readback = await amounts(s, task)
        assert readback['lines'] == draft['lines'] and readback['rates'] == draft['rates']
