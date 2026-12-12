"""AC-04 / PAY-G01，同一合成员工月薪满勤、三项收入和累计预扣的隔离回归。"""

from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.api.deps import get_current_principal
from app.main import app
from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.payroll import SalaryItem, TaxLedger
from tests.test_annual_payroll_api import december
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import accounts, payroll_transactions


ROOT = '/api/v1/payroll'
PERIODS = ((date(2026, 11, 1), date(2026, 11, 30)), (date(2026, 12, 1), date(2026, 12, 31)))
GRANTS = ['payroll:read', 'payroll:calculate', 'payroll:lock']
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}
EARNINGS = {'BASE': D(25000), 'POSITION': D(3000), 'MEAL': D(1000)}


def good(response):
    assert response.status_code == 200, response.text
    return response.json()


async def independent_reader(s, specialist):
    assert get_current_principal not in app.dependency_overrides
    reader, response = await s.login(is_admin=True)
    good(response)
    assert reader.cookies['session_id'] != specialist.cookies['session_id']
    assert good(await reader.get('/api/v1/auth/me'))['user_id'] == s.aid
    return reader


@asynccontextmanager
async def prepared_full_attendance(s):
    await december(s)
    async with s.factory.begin() as db:
        rest = AttendanceShift(code='G01-' + uuid4().hex[:14], name='PAY-G01 休息班', shift_kind='rest',
                               start_minute=0, end_minute=0, status='active')
        db.add(rest)
        await db.flush()
        rest_id = rest.id
        schedules = (await db.scalars(select(ShiftSchedule).where(
            ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date.between(PERIODS[0][0], PERIODS[-1][1]),
        ))).all()
        assert len(schedules) == 61
        weekends = [row for row in schedules if row.work_date.weekday() >= 5]
        for row in weekends:
            row.shift_id = rest_id
        await db.execute(delete(PunchRecord).where(
            PunchRecord.employee_id == s.eid, PunchRecord.work_date.in_([row.work_date for row in weekends]),
        ))
        profile = (await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))).one()
        profile.monthly_salary = EARNINGS['BASE']
        base = (await db.scalars(select(SalaryItem).where(
            SalaryItem.scheme_id == s.schemes[0], SalaryItem.code == 'BASE',
        ))).one()
        base.formula = 'base_salary * attendance_factor'
        # 岗位和餐补按本演示方案的固定应税项设置，不依赖当前未取档案值的同名变量。
        db.add_all([
            SalaryItem(scheme_id=s.schemes[0], code=code, name=name, formula=str(EARNINGS[code]),
                       item_type='income', taxable=True)
            for code, name in [('POSITION', '演示岗位工资'), ('MEAL', '演示餐补')]
        ])
    try:
        for start, end in PERIODS:
            dates = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
            good(await s.a.post('/api/v1/attendance/calculate', json={
                'employee_ids': [s.eid], 'start_date': str(start), 'end_date': str(end), 'use_schedule': True,
            }))
            async with s.factory() as db:
                daily = (await db.scalars(select(DailyAttendance).where(
                    DailyAttendance.employee_id == s.eid, DailyAttendance.work_date.between(start, end),
                ).order_by(DailyAttendance.work_date))).all()
                assert [row.work_date for row in daily] == dates
                assert {row.work_date for row in daily if row.standard_minutes > 0} == {
                    day for day in dates if day.weekday() < 5
                }
                for row in daily:
                    expected = 480 if row.work_date.weekday() < 5 else 0
                    assert row.actual_minutes == row.standard_minutes == expected
                    assert not row.is_missing_punch and not row.is_absent and row.leave_minutes == 0
                    assert (row.workday_ot_minutes, row.restday_ot_minutes, row.holiday_ot_minutes) == (0, 0, 0)
        yield
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                          DailyAttendance.shift_id == rest_id))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                                                        ShiftSchedule.shift_id == rest_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == rest_id))


async def wage_path(reader, task_id, eid, period):
    task = good(await reader.get(f'{ROOT}/tasks/{task_id}/details'))
    [row] = task['items']
    assert (row['employee_id'], row['period']) == (eid, period)
    return f'{ROOT}/details/{row["id"]}'


def assert_wage(view, status, period, tax, net):
    assert view['status'] == status and view['period'] == period
    incomes = [row for row in view['items'] if row['item_type'] == 'income']
    assert len(incomes) == 3 and {row['code']: D(row['amount']) for row in incomes} == EARNINGS
    assert D(view['gross_pay']) == sum(EARNINGS.values()) == D(29000)
    assert (D(view['si_employee']), D(view['hf_employee'])) == (D(500), D(100))
    [deduction] = [row for row in view['items'] if row['item_type'] == 'deduction']
    assert (deduction['code'], D(deduction['amount'])) == ('SIHF', D(600))
    assert (D(view['tax']), D(view['net_pay']), D(view['final_net_pay'])) == (D(tax), D(net), D(net))
    assert view['adjustments'] == []


async def tax_basis(reader, eid):
    return good(await reader.get(f'{ROOT}/tax/employees/{eid}/basis', params={'period': '2026-12'}))


async def ledger_row(s):
    async with s.factory() as db:
        return (await db.execute(select(TaxLedger.__table__).where(
            TaxLedger.employee_id == s.eid, TaxLedger.tax_year == 2026,
        ))).one_or_none()


@pytest.mark.asyncio
async def test_pay_g01_full_attendance_uses_three_income_lines_and_cumulative_withholding(payroll_transactions):
    s = payroll_transactions
    async with prepared_full_attendance(s):
        specialist = await role_login(s, GRANTS, VISIBLE)
        me = good(await specialist.get('/api/v1/auth/me'))
        assert me['user_id'] == s.uid and not me['is_super'] and set(me['permissions']) == set(GRANTS)
        data = {'scheme_id': s.schemes[0], 'employee_ids': [s.eid]}
        first = good(await specialist.post(ROOT + '/calculate', json={**data, 'period': '2026-11'}))
        reader = await independent_reader(s, specialist)
        assert await ledger_row(s) is None
        path_first = await wage_path(reader, first['task_id'], s.eid, '2026-11')
        assert_wage(good(await reader.get(path_first)), 'draft', '2026-11', tax=702, net=27698)
        assert good(await specialist.post(f"{ROOT}/tasks/{first['task_id']}/lock", json={}))['status'] == 'locked'
        first_locked = good(await reader.get(path_first))
        assert_wage(first_locked, 'locked', '2026-11', tax=702, net=27698)
        first_ledger = await ledger_row(s)
        assert (first_ledger.months_paid, first_ledger.cumulative_income, first_ledger.cumulative_special_deduction,
                first_ledger.cumulative_tax_paid) == (11, D(29000), D(600), D(702))
        opening = await tax_basis(reader, s.eid)
        assert opening['employed_months'] == 2 and D(opening['ledger']['cumulative_tax_paid']) == D(702)

        second = good(await specialist.post(ROOT + '/calculate', json={**data, 'period': '2026-12'}))
        assert second['task_id'] != first['task_id'] and second['employee_count'] == 1
        # 累计应税 58000 - 1200 - 10000 = 46800，累计税 46800 × 10% - 2520 = 2160。
        # 12 月预扣 2160 - 702 = 1458，实发 29000 - 600 - 1458 = 26942。
        assert (D(second['total_tax']), D(second['total_net'])) == (D(1458), D(26942))
        path_second = await wage_path(reader, second['task_id'], s.eid, '2026-12')
        draft = good(await reader.get(path_second))
        assert_wage(draft, 'draft', '2026-12', tax=1458, net=26942)
        expected_tax = {
            'cumulative_taxable': D(46800), 'tax_rate': D('.10'), 'quick_deduction': D(2520),
            'cumulative_tax_due': D(2160), 'cumulative_tax_paid_before': D(702), 'month_tax': D(1458),
        }
        assert {key: D(draft['tax_explanation'][key]) for key in expected_tax} == expected_tax
        assert await ledger_row(s) == first_ledger and await tax_basis(reader, s.eid) == opening

        receipt = good(await specialist.post(f"{ROOT}/tasks/{second['task_id']}/lock", json={}))
        assert (receipt['task_id'], receipt['status'], receipt['employee_count']) == (second['task_id'], 'locked', 1)
        fresh = await independent_reader(s, specialist)
        assert fresh.cookies['session_id'] != reader.cookies['session_id']
        assert await wage_path(fresh, second['task_id'], s.eid, '2026-12') == path_second
        locked = good(await fresh.get(path_second))
        assert_wage(locked, 'locked', '2026-12', tax=1458, net=26942)
        assert locked['items'] == draft['items'] and locked['tax_explanation'] == draft['tax_explanation']
        assert good(await fresh.get(path_first)) == first_locked
        ledger = await ledger_row(s)
        assert (ledger.id, ledger.version, ledger.months_paid) == (first_ledger.id, first_ledger.version + 1, 12)
        expected_ledger = {'cumulative_income': D(58000), 'cumulative_tax_free': D(0),
                           'cumulative_special_deduction': D(1200), 'cumulative_special_additional': D(0),
                           'cumulative_other_deduction': D(0), 'cumulative_tax_paid': D(2160)}
        basis = await tax_basis(fresh, s.eid)
        assert basis['ledger']['verified'] and basis['ledger']['months_paid'] == 12
        assert {key: D(basis['ledger'][key]) for key in expected_ledger} == expected_ledger
        assert {key: getattr(ledger, key) for key in expected_ledger} == expected_ledger
