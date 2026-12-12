"""个人打卡宽限只改变异常，实际工资公式、应发、个税和实发保持。"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.models.attendance import AttendanceShift, PunchRecord, ShiftSchedule
from app.models.attendance_punch_tolerance import AttendancePunchTolerance, AttendancePunchToleranceEmployee
from app.models.payroll import SalaryItem, TaxLedger
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_overtime_compensation import payroll_specialist
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


DAY = date(2026, 11, 2)
PERIOD = '2026-11'
DAY_RANGE = {'start_date': str(DAY), 'end_date': str(DAY)}
MONTH_RANGE = {'start_date': '2026-11-01', 'end_date': '2026-11-30'}
RULES = '/api/v1/attendance/settings/punch-tolerances'
CALCULATE_ATTENDANCE = '/api/v1/attendance/calculate'
PAY_FORMULA = 'base_salary - late_minutes * 10'
EXPECTED = {
    'gross_pay': Decimal('99970.00'),
    'tax': Decimal('6917.00'),
    'net_pay': Decimal('92453.00'),
}


def checked(response, expected_status=200):
    assert response.status_code == expected_status, response.text
    return response.json()


@pytest.mark.asyncio
async def test_personal_tolerance_does_not_change_actual_payroll_or_tax(payroll_transactions):
    s = payroll_transactions
    employee_id = s.eid
    scheme_id = s.schemes[0]
    async with s.factory.begin() as db:
        shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == employee_id, ShiftSchedule.work_date == DAY))
        shift = await db.get(AttendanceShift, shift_id)
        shift.late_tolerance_minutes = 5
        punch = await db.scalar(select(PunchRecord).where(PunchRecord.employee_id == employee_id,
            PunchRecord.work_date == DAY, PunchRecord.punch_type == 'punch_in'))
        assert punch.punch_minute == 540
        punch.punch_minute = 548

        base = await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == scheme_id,
                                                       SalaryItem.code == 'BASE'))
        base.formula = PAY_FORMULA
        db.add(SalaryItem(scheme_id=scheme_id, code='LATE_CHECK', name='计薪迟到分钟',
                          formula='late_minutes', item_type='statistical', calc_order=2))

    async def punch_evidence():
        async with s.factory() as db:
            rows = await db.execute(select(PunchRecord.id, PunchRecord.punch_type, PunchRecord.punch_minute,
                                           PunchRecord.external_id, PunchRecord.content_hash).where(
                PunchRecord.employee_id == employee_id, PunchRecord.work_date == DAY).order_by(PunchRecord.punch_type))
            return rows.all()

    async def attendance_day():
        result = checked(await s.a.get('/api/v1/attendance/daily', params=DAY_RANGE))
        return next(row for row in result['items'] if row['employee_id'] == employee_id)

    specialist = await payroll_specialist(s)
    me = checked(await specialist.get('/api/v1/auth/me'))
    assert specialist.cookies.get('session_id') and me['is_super'] is False

    async def trial():
        calculation = checked(await specialist.post('/api/v1/payroll/calculate', json={
            'period': PERIOD, 'scheme_id': scheme_id, 'employee_ids': [employee_id],
        }))
        assert calculation['employee_count'] == 1
        assert Decimal(calculation['total_tax']) == EXPECTED['tax']
        assert Decimal(calculation['total_net']) == EXPECTED['net_pay']
        task_id = calculation['task_id']
        listed = checked(await specialist.get(f'/api/v1/payroll/tasks/{task_id}/details'))
        assert listed['total'] == 1 and listed['items'][0]['employee_id'] == employee_id
        detail_id = listed['items'][0]['id']
        detail = checked(await specialist.get(f'/api/v1/payroll/details/{detail_id}'))
        assert detail['status'] == 'draft' and not detail['attendance_needs_refresh']
        amounts = {key: Decimal(detail[key]) for key in EXPECTED}
        assert amounts == EXPECTED
        lines = {item['code']: item for item in detail['items']}
        assert (lines['BASE']['formula'], Decimal(lines['BASE']['amount'])) == (PAY_FORMULA, EXPECTED['gross_pay'])
        assert (lines['LATE_CHECK']['formula'], Decimal(lines['LATE_CHECK']['amount'])) == (
            'late_minutes', Decimal('3'))
        return amounts, Decimal(lines['LATE_CHECK']['amount'])

    recalculated = checked(await s.a.post(CALCULATE_ATTENDANCE, json={
        **MONTH_RANGE, 'employee_ids': [employee_id],
    }))
    assert recalculated['computed_days'] == 30
    original_cards = await punch_evidence()
    assert [(row.punch_type, row.punch_minute) for row in original_cards] == [
        ('punch_in', 548), ('punch_out', 1080),
    ]
    original = await attendance_day()
    assert not original['needs_recalculation']
    assert (original['standard_minutes'], original['actual_minutes']) == (480, 472)
    assert (original['actual_late_minutes'], original['late_minutes'], original['late_abnormal']) == (8, 3, True)
    original_amounts = await trial()

    rule_id = None
    try:
        draft = checked(await s.a.post(RULES, json={
            **DAY_RANGE, 'employee_ids': [employee_id], 'name': '工资核对期间的个人八分钟宽限',
            'late_tolerance': 8, 'early_tolerance': 0,
        }), 201)
        rule_id = draft['id']
        active = checked(await s.a.post(f'{RULES}/{rule_id}/activate', json={'reason': '核对异常和工资口径'}))
        assert (active['status'], active['late_tolerance']) == ('active', 8)
        assert (await attendance_day())['needs_recalculation']
        recalculated = checked(await s.a.post(CALCULATE_ATTENDANCE, json={
            **DAY_RANGE, 'employee_ids': [employee_id],
        }))
        assert recalculated['computed_days'] == 1
        current = await attendance_day()
        assert not current['needs_recalculation'] and current['id'] == original['id']
        assert (current['actual_late_minutes'], current['late_minutes'], current['late_abnormal']) == (8, 3, False)
        assert (current['standard_minutes'], current['actual_minutes']) == (480, 472)
        assert await punch_evidence() == original_cards
        assert await trial() == original_amounts
        async with s.factory() as db:
            assert (await db.get(AttendanceShift, shift_id)).late_tolerance_minutes == 5
            assert await db.scalar(select(TaxLedger.id).where(TaxLedger.employee_id == employee_id)) is None
    finally:
        if rule_id is not None:
            async with s.factory.begin() as db:
                await db.execute(delete(AttendancePunchToleranceEmployee).where(
                    AttendancePunchToleranceEmployee.rule_id == rule_id))
                await db.execute(delete(AttendancePunchTolerance).where(AttendancePunchTolerance.id == rule_id))


@pytest.mark.asyncio
async def test_pay_g03_three_late_arrivals_keep_payroll_minutes_after_personal_tolerance(payroll_transactions):
    s = payroll_transactions
    employee_id = s.eid
    scheme_id = s.schemes[0]
    dates = (DAY, date(2026, 11, 3), date(2026, 11, 4))
    days = tuple(day.isoformat() for day in dates)
    period_range = {'start_date': days[0], 'end_date': days[-1]}
    actual_minutes = (5, 8, 11)
    payroll_minutes = (0, 3, 6)
    # 仅为合成方案：月薪 100000 元，原计薪迟到共 9 分钟，每分钟扣 10 元。
    expected_gross = Decimal('99910.00')

    async with s.factory.begin() as db:
        shifts = list(await db.scalars(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == employee_id, ShiftSchedule.work_date.in_(dates))))
        assert len(shifts) == 3 and len(set(shifts)) == 1
        shift_id = shifts[0]
        shift = await db.get(AttendanceShift, shift_id)
        assert shift.start_minute == 540 and shift.end_minute == 1080
        shift.late_tolerance_minutes = 5
        for day, minutes in zip(dates, actual_minutes):
            punch = await db.scalar(select(PunchRecord).where(PunchRecord.employee_id == employee_id,
                PunchRecord.work_date == day, PunchRecord.punch_type == 'punch_in'))
            assert punch.punch_minute == 540
            punch.punch_minute += minutes
        base = await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == scheme_id,
                                                       SalaryItem.code == 'BASE'))
        base.formula = PAY_FORMULA
        db.add(SalaryItem(scheme_id=scheme_id, code='LATE_CHECK', name='计薪迟到分钟',
                          formula='late_minutes', item_type='statistical', calc_order=2))

    async def punch_evidence():
        async with s.factory() as db:
            rows = await db.execute(select(PunchRecord.id, PunchRecord.work_date, PunchRecord.punch_type,
                PunchRecord.punch_minute, PunchRecord.external_id, PunchRecord.content_hash).where(
                    PunchRecord.employee_id == employee_id, PunchRecord.work_date.in_(dates))
                .order_by(PunchRecord.work_date, PunchRecord.punch_type))
            return rows.all()

    async def attendance_rows():
        report = checked(await s.a.get('/api/v1/attendance/daily', params={**period_range, 'page_size': 200}))
        rows = {row['work_date']: row for row in report['items'] if row['employee_id'] == employee_id}
        assert set(rows) == set(days)
        return [rows[day] for day in days]

    async def verify_attendance(abnormal):
        rows = await attendance_rows()
        assert all(not row['needs_recalculation'] for row in rows)
        assert [(row['standard_minutes'], row['actual_minutes']) for row in rows] == [
            (480, 475), (480, 472), (480, 469),
        ]
        assert tuple(row['actual_late_minutes'] for row in rows) == actual_minutes
        assert tuple(row['late_minutes'] for row in rows) == payroll_minutes
        assert tuple(row['late_abnormal'] for row in rows) == abnormal
        assert sum(row['actual_late_minutes'] for row in rows) == 24
        assert sum(row['late_minutes'] for row in rows) == 9
        return [row['id'] for row in rows]

    specialist = await payroll_specialist(s)
    me = checked(await specialist.get('/api/v1/auth/me'))
    assert me['user_id'] == s.uid and me['is_super'] is False

    async def trial():
        calculated = checked(await specialist.post('/api/v1/payroll/calculate', json={
            'period': PERIOD, 'scheme_id': scheme_id, 'employee_ids': [employee_id],
        }))
        assert calculated['employee_count'] == 1
        task_id = calculated['task_id']
        listed = checked(await specialist.get(f'/api/v1/payroll/tasks/{task_id}/details'))
        assert listed['total'] == 1 and listed['items'][0]['employee_id'] == employee_id
        detail = checked(await specialist.get(f"/api/v1/payroll/details/{listed['items'][0]['id']}"))
        assert detail['status'] == 'draft' and not detail['attendance_needs_refresh']
        assert Decimal(detail['gross_pay']) == expected_gross
        lines = {item['code']: item for item in detail['items']}
        assert (lines['BASE']['formula'], Decimal(lines['BASE']['amount'])) == (PAY_FORMULA, expected_gross)
        assert (lines['LATE_CHECK']['formula'], Decimal(lines['LATE_CHECK']['amount'])) == (
            'late_minutes', Decimal('9'))
        return task_id

    recalc = checked(await s.a.post(CALCULATE_ATTENDANCE, json={**MONTH_RANGE, 'employee_ids': [employee_id]}))
    assert recalc['computed_days'] == 30
    original_cards = await punch_evidence()
    assert [(row.work_date, row.punch_type, row.punch_minute) for row in original_cards] == [
        (day, kind, minute)
        for day, late in zip(dates, actual_minutes)
        for kind, minute in [('punch_in', 540 + late), ('punch_out', 1080)]
    ]
    original_rows = await verify_attendance((False, True, True))
    original_task = await trial()

    rule_id = None
    try:
        draft = checked(await s.a.post(RULES, json={
            **period_range, 'employee_ids': [employee_id], 'name': '三次迟到的个人八分钟宽限',
            'late_tolerance': 8, 'early_tolerance': 0,
        }), 201)
        rule_id = draft['id']
        active = checked(await s.a.post(f'{RULES}/{rule_id}/activate', json={'reason': '核对日报异常及合成计薪'}))
        assert (active['status'], active['late_tolerance']) == ('active', 8)
        assert all(row['needs_recalculation'] for row in await attendance_rows())
        recalc = checked(await s.a.post(CALCULATE_ATTENDANCE, json={**period_range, 'employee_ids': [employee_id]}))
        assert recalc['computed_days'] == 3
        assert await verify_attendance((False, False, True)) == original_rows
        assert await punch_evidence() == original_cards
        assert await trial() == original_task
        async with s.factory() as db:
            assert (await db.get(AttendanceShift, shift_id)).late_tolerance_minutes == 5
    finally:
        if rule_id is not None:
            async with s.factory.begin() as db:
                await db.execute(delete(AttendancePunchToleranceEmployee).where(
                    AttendancePunchToleranceEmployee.rule_id == rule_id))
                await db.execute(delete(AttendancePunchTolerance).where(AttendancePunchTolerance.id == rule_id))
