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
