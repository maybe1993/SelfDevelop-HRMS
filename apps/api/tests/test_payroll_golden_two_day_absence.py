"""PAY-G02，固定月薪两日核定旷工和原工资保护。仅服务器隔离库。"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.models.attendance import DailyAttendance, PunchRecord
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem, SalaryScheme
from app.models.system import Employee
from app.services.attendance_closing_execution import source_state
from tests.test_annual_payroll_api import prepare_31_day_month
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import day, statement
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401


ROOT = '/api/v1/payroll'
PERIOD_LOCKS = '/api/v1/attendance/settings/period-locks'
ABSENT_DAYS = (day(16), day(17))


def reply(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def old_batch(sample, task_id):
    async with sample.factory() as db:
        detail_ids = select(PayrollDetail.id).where(
            PayrollDetail.task_id == task_id, PayrollDetail.employee_id == sample.eid,
        )
        queries = (
            select(PayrollTask.__table__).where(PayrollTask.id == task_id),
            select(PayrollDetail.__table__).where(PayrollDetail.id.in_(detail_ids)),
            select(PayrollDetailItem.__table__).where(PayrollDetailItem.detail_id.in_(detail_ids))
            .order_by(PayrollDetailItem.id),
        )
        return [(await db.execute(query)).all() for query in queries]


async def absence_rows(sample):
    async with sample.factory() as db:
        rows = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id == sample.eid, DailyAttendance.work_date.in_(ABSENT_DAYS),
        ).order_by(DailyAttendance.work_date))).all()
        assert [row.work_date for row in rows] == list(ABSENT_DAYS)
        return rows


@pytest.mark.asyncio
async def test_two_days_confirmed_absence_deducts_2000_and_keeps_previous_locked_wage(payroll_transactions):
    sample = payroll_transactions
    scope = ['attendance:write', 'attendance:calculate', 'payroll:read', 'payroll:calculate', 'payroll:lock']
    clerk = await role_login(sample, scope, {'payroll:view_amount': {'payroll': 'visible'}})
    identity = reply(await clerk.get('/api/v1/auth/me'))
    assert not identity['is_super'] and identity['user_id'] == sample.uid
    assert set(identity['permissions']) == set(scope)
    attendance_lock = None

    async with sample.factory.begin() as db:
        person = await db.get(Employee, sample.eid)
        person.hire_date = datetime(2026, 10, 1, tzinfo=timezone.utc)
        salary = (await db.execute(select(SalaryProfile).where(SalaryProfile.employee_id == sample.eid))).scalar_one()
        salary.monthly_salary = Decimal('21750')
        scheme = await db.get(SalaryScheme, sample.schemes[0])
        assert scheme.day_count_mode == 'fixed_21_75'
        db.add(SalaryItem(scheme_id=scheme.id, code='ABS', name='已核定旷工扣款',
                          formula='hourly_rate * absent_minutes / 60', item_type='deduction',
                          taxable=True, calc_order=10))
    # 同一员工和方案的十月正常工资走完整试算及锁定，供十一月回读核对。
    await prepare_31_day_month(sample, '2026-10')
    request = dict(scheme_id=sample.schemes[0], employee_ids=[sample.eid])
    october = reply(await clerk.post(ROOT + '/calculate', json={**request, 'period': '2026-10'}))
    october_task = october['task_id']
    reply(await clerk.post(f'{ROOT}/tasks/{october_task}/lock', json={}))
    protected_october = await old_batch(sample, october_task)
    [old_detail] = protected_october[1]
    old_url = f'{ROOT}/details/{old_detail.id}'
    old_view = reply(await clerk.get(old_url))
    assert old_detail.status == 'locked'
    assert (old_detail.gross_pay, old_detail.taxable_income, old_detail.tax, old_detail.net_pay) == (
        21750, 21750, Decimal('484.50'), Decimal('20665.50'),
    )

    try:
        async with sample.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(
                PunchRecord.employee_id == sample.eid, PunchRecord.work_date.in_(ABSENT_DAYS),
            ))
        refreshed = reply(await clerk.post('/api/v1/attendance/calculate', json={
            'employee_ids': [sample.eid], 'start_date': '2026-11-01', 'end_date': '2026-11-30',
        }))
        assert refreshed['computed_days'] == 30
        before_sources = [source_state(row) for row in await absence_rows(sample)]

        dates = dict(employee_ids=[sample.eid], start_date=str(ABSENT_DAYS[0]), end_date=str(ABSENT_DAYS[-1]))
        preview = reply(await clerk.post(PERIOD_LOCKS + '/preview', json=dates))
        assert preview['complete'] and preview['total_projected_absent_minutes'] == 960
        assert [row['projected_absent_minutes'] for row in preview['rows']] == [480, 480]
        attendance_lock = reply(await clerk.post(PERIOD_LOCKS, json={
            **dates, 'name': '合成两天旷工核定', 'reason': '逐日核实两天均无出勤后确认',
            'preview_token': preview['preview_token'],
        }), 201)
        assert attendance_lock['closing_confirmed']
        approved_days = await absence_rows(sample)
        assert [source_state(row) for row in approved_days] == before_sources
        assert [row.closing_result['absent_minutes'] for row in approved_days] == [480, 480]
        assert all(row.closing_basis['event_id'] == attendance_lock['event_id'] for row in approved_days)
        async with sample.factory() as db:
            event = await db.get(AttendanceLockEvent, attendance_lock['event_id'])
            assert event.action == 'locked'
            original_event_basis = event.closing_basis
            assert {row['daily_id'] for row in original_event_basis['rows']} == {row.id for row in approved_days}

        before_trial = await statement(sample)
        trial = reply(await clerk.post(ROOT + '/calculate', json={**request, 'period': '2026-11'}))
        assert trial['task_id'] == sample.tids[0] and trial['task_id'] != october_task
        draft = await statement(sample)
        assert draft['tax'] == before_trial['tax']
        detail = draft['detail']
        assert detail['status'] == 'draft'
        wage_fields = ('gross_pay', 'taxable_income', 'si_employee', 'hf_employee', 'tax', 'net_pay')
        expected = (21750, 19750, 500, 100, Decimal('424.50'), Decimal('18725.50'))
        assert tuple(detail[field] for field in wage_fields) == expected
        basis = detail['absence_payroll_basis']
        assert basis['absent_minutes'] == detail['attendance_snapshot']['closing_attendance']['absent_minutes'] == 960
        assert tuple(Decimal(basis['fields'][key]) for key in ('standard_workdays', 'daily_work_hours', 'hourly_rate')) == (
            Decimal('21.75'), 8, 125,
        )
        assert tuple(Decimal(basis['result'][key]) for key in (
            'pre_tax_effect', 'ratio_effect', 'explicit_effect', 'tax_income_reduction',
        )) == (2000, 0, 2000, 2000)
        amounts = {key: row['amount'] for key, row in draft['lines'].items()}
        assert amounts == {'BASE': 21750, 'SIHF': 600, 'ABS': 2000}
        assert await old_batch(sample, october_task) == protected_october

        lock_url = f'{ROOT}/tasks/{trial["task_id"]}/lock'
        reply(await clerk.post(lock_url, json={}))
        locked = await statement(sample)
        assert locked['detail']['id'] == detail['id'] and locked['detail']['status'] == 'locked'
        assert locked['lines'] == draft['lines']
        for field in (*wage_fields, 'tax_snapshot', 'absence_payroll_basis', 'attendance_snapshot', 'salary_rate_basis'):
            assert locked['detail'][field] == detail[field], field
        [old_tax], [new_tax] = before_trial['tax'], locked['tax']
        assert new_tax['id'] == old_tax['id'] and new_tax['version'] == old_tax['version'] + 1
        assert (new_tax['cumulative_income'], new_tax['cumulative_special_deduction'],
                new_tax['cumulative_tax_paid'], new_tax['months_paid']) == (41500, 1200, 909, 11)

        observer, login = await sample.login()
        assert login.status_code == 200 and observer.cookies['session_id'] != clerk.cookies['session_id']
        assert not reply(await observer.get('/api/v1/auth/me'))['is_super']
        current = reply(await observer.get(f'{ROOT}/details/{detail["id"]}'))
        assert current['employee_id'] == sample.eid and current['period'] == '2026-11' and current['status'] == 'locked'
        assert tuple(Decimal(current[key]) for key in ('gross_pay', 'tax', 'net_pay', 'final_net_pay')) == (
            21750, Decimal('424.50'), Decimal('18725.50'), Decimal('18725.50'),
        )
        assert {row['code']: Decimal(row['amount']) for row in current['items']} == amounts
        assert current['attendance_explanation']['absent_minutes'] == 960
        assert Decimal(current['attendance_explanation']['absence_payroll_effect']) == 2000
        assert reply(await observer.get(old_url)) == old_view
        assert await old_batch(sample, october_task) == protected_october
        assert reply(await clerk.post(lock_url, json={}))['idempotent'] is True
        assert await statement(sample) == locked

        after_days = await absence_rows(sample)
        assert [source_state(row) for row in after_days] == before_sources
        assert [row.closing_basis for row in after_days] == [row.closing_basis for row in approved_days]
        async with sample.factory() as db:
            event = await db.get(AttendanceLockEvent, attendance_lock['event_id'])
            assert event.action == 'locked' and event.closing_basis == original_event_basis
    finally:
        if attendance_lock is not None:
            async with sample.factory.begin() as db:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == attendance_lock['id']))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == attendance_lock['id']))
