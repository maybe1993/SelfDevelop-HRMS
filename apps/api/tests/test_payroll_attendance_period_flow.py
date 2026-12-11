"""工资程序从已指定的考勤期间取数，两笔工资各自核对、锁定。"""
import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendancePeriod, AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayslipIssue, SalaryItem, SalaryScheme
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee
from tests.rbac_client import patch_user
from tests.test_insurance_piecework_visibility import role_login
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


ROOT = '/api/v1'
NOV = '2026-11'
DEC = '2026-12'


@pytest_asyncio.fixture
async def period_case(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        employee = await db.get(Employee, s.eid)
        employee.hire_date = datetime(2026, 10, 1, tzinfo=timezone.utc)
        profile = await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))
        profile.monthly_salary = Decimal('8700')
        db.add(SalaryProfile(employee_id=s.eid, effective_from=date(2026, 11, 16),
                             monthly_salary=Decimal('17400'), status='active'))
        db.add(SalaryProfile(employee_id=s.eid, effective_from=date(2026, 11, 29),
                             monthly_salary=Decimal('26100'), status='active'))
        rest = AttendanceShift(code=uuid4().hex[:16], name='尾期休息班', shift_kind='rest',
                               start_minute=0, end_minute=0, status='active')
        db.add(rest)
        await db.flush()
        rest_id = rest.id
        for n in (27, 28):
            rest_date = date(2026, 11, n)
            schedule = await db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                ShiftSchedule.work_date == rest_date))
            schedule.shift_id = rest_id
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid, PunchRecord.work_date == rest_date))
        period = AttendancePeriod(name='合成跨月考勤' + uuid4().hex[:10], start_day=26, end_day=56,
                                  cross_month=True, scope_type='all', status='active')
        db.add(period)
        await db.flush()
        period_id = period.id
        db.add(SalaryItem(scheme_id=s.schemes[0], code='OT', name='工作日加班费',
                          formula='workday_ot_pay', item_type='income'))
        shift = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date == date(2026, 11, 2)))
        original_work = await db.get(AttendanceShift, shift)
        assert original_work.shift_kind == 'fixed' and shift != rest_id
        assert (original_work.start_minute, original_work.end_minute, original_work.break_start_minute,
                original_work.break_end_minute) == (540, 1080, 720, 780)
        for i in range(6):
            day = date(2026, 10, 26) + timedelta(days=i)
            db.add(ShiftSchedule(employee_id=s.eid, work_date=day, shift_id=shift))
            for side, minute in [('punch_in', 540), ('punch_out', 1140 if i == 0 else 1080)]:
                db.add(PunchRecord(employee_id=s.eid, work_date=day, punch_type=side, punch_minute=minute,
                                   source_system='csv', external_id=uuid4().hex, content_hash='a' * 64))
        for day in [16, 26, 30]:
            punch = await db.scalar(select(PunchRecord).where(PunchRecord.employee_id == s.eid,
                PunchRecord.work_date == date(2026, 11, day), PunchRecord.punch_type == 'punch_out'))
            punch.punch_minute = 1140
        november_tax = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))
        db.add(PayrollTaxInput(employee_id=s.eid, period=DEC, version=1, policy_id=november_tax.policy_id,
            created_by=s.aid, parameters=november_tax.parameters, reason='合成跨月工资核对'))
        await db.commit()
    try:
        response = await s.a.post(ROOT + '/attendance/calculate', json={
            'employee_ids': [s.eid], 'start_date': '2026-10-26', 'end_date': '2026-11-30'})
        assert response.status_code == 200, response.text
        async with s.factory() as db:
            rows = dict((await db.execute(select(DailyAttendance.work_date, DailyAttendance.standard_minutes)
                        .where(DailyAttendance.employee_id == s.eid))).all())
        first = date(2026, 10, 26)
        assert rows == {first + timedelta(days=n): (0 if first + timedelta(days=n) in
                        {date(2026, 11, 27), date(2026, 11, 28)} else 480) for n in range(36)}
        yield s, period_id
    finally:
        async with s.factory() as db:
            await db.execute(delete(PayrollAttendancePeriod).where(PayrollAttendancePeriod.employee_id == s.eid))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == period_id))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                           DailyAttendance.shift_id == rest_id))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                                                         ShiftSchedule.shift_id == rest_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == rest_id))
            await db.commit()


async def assign(s, pid, month, first, last):
    return await s.a.post(ROOT + '/payroll/attendance-periods', json={'employee_ids': [s.eid],
        'period_id': pid, 'pay_month': month, 'start_date': first, 'end_date': last})


async def trial(s, month):
    return await s.a.post(ROOT + '/payroll/calculate', json={
        'employee_ids': [s.eid], 'period': month, 'scheme_id': s.schemes[0]})


async def lock(s, task):
    return await s.a.post(f'{ROOT}/payroll/tasks/{task}/lock', json={})


async def amounts(s, task):
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task))
        rows = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id))).all()
        return {'lines': {r.item_code: r.amount for r in rows}, 'gross': detail.gross_pay, 'tax': detail.tax,
                'net': detail.net_pay, 'tax_basis': detail.tax_snapshot, 'insurance': detail.insurance_basis,
                'attendance': detail.attendance_snapshot, 'window': detail.attendance_period_basis,
                'rates': detail.salary_rate_basis, 'status': detail.status}


@pytest.mark.asyncio
@pytest.mark.parametrize('prorated_scheme,day_count_mode', [
    pytest.param(False, 'fixed_21_75', id='False'),
    pytest.param(True, 'fixed_21_75', id='True'),
    pytest.param(False, 'scheduled_days', id='scheduled_days'),
])
async def test_shifted_windows_keep_two_pay_months_and_settle_departure_once(period_case, prorated_scheme, day_count_mode):
    s, pid = period_case
    scheduled = day_count_mode == 'scheduled_days'
    async with s.factory() as db:
        employee = await db.get(Employee, s.eid)
        employee.status = 'left'
        employee.leave_date = datetime(2026, 11, 30, tzinfo=timezone.utc)
        employee.last_pay_date = date(2026, 11, 30)
        line = await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == s.schemes[0], SalaryItem.code == 'BASE'))
        db.add(SalaryItem(scheme_id=s.schemes[0], code='MONTHLY', name='月薪标准', formula='ROUND((base_salary), 2)',
                          item_type='statistical'))
        line.formula = 'MONTHLY * attendance_factor' if prorated_scheme else 'ROUND(MONTHLY, 2) - hourly_rate * absent_minutes / 60'
        if scheduled:
            scheme = await db.get(SalaryScheme, s.schemes[0])
            scheme.day_count_mode = day_count_mode
        await db.commit()
    assert (await assign(s, pid, NOV, '2026-10-26', '2026-11-25')).status_code == 200
    assert (await assign(s, pid, DEC, '2026-11-26', '2026-12-25')).status_code == 200
    old = await amounts(s, s.tids[0])
    assert old['window'] is None
    response = await lock(s, s.tids[0])
    assert response.status_code == 409, response.text
    assert await amounts(s, s.tids[0]) == old
    response = await trial(s, NOV)
    assert response.status_code == 200, response.text
    first = await amounts(s, s.tids[0])
    assert first['window']['start_date'] == '2026-10-26' and first['attendance']['days'] == 31
    assert first['lines']['BASE'] == Decimal('11506.45')  # (8700×21 + 17400×10) ÷31
    first_overtime = Decimal('157.86') if scheduled else Decimal('225')  # 两天各一小时，按31或21.75天折算时薪
    assert first['lines']['OT'] == first_overtime
    assert first['gross'] == Decimal('11506.45') + first_overtime
    assert first['tax_basis']['period'] == first['insurance']['period'] == NOV
    assert (await trial(s, NOV)).status_code == 200
    assert await amounts(s, s.tids[0]) == first
    response = await lock(s, s.tids[0])
    assert response.status_code == 200, response.text
    locked_first = await amounts(s, s.tids[0])
    response = await trial(s, DEC)
    assert response.status_code == 200, response.text
    tail_task = response.json()['task_id']
    tail = await amounts(s, tail_task)
    assert tail['window']['start_date'] == '2026-11-26' and tail['attendance']['days'] == 5
    assert [(Decimal(r['monthly']), r['workdays']) for r in tail['rates']['segments']] == [
        (Decimal('17400'), 1), (Decimal('26100'), 2)]
    tail_overtime = Decimal('2718.75') if scheduled else Decimal('375')  # 两天各一小时，按3或21.75天折算时薪
    assert tail['lines']['OT'] == tail_overtime
    expected = Decimal('3867.44') if prorated_scheme else Decimal('3200')  # 23200×0.1667 或 800×1＋1200×2
    assert tail['lines']['BASE'] == expected and tail['gross'] == expected + tail_overtime
    review = await s.a.get(f'{ROOT}/payroll/tasks/{tail_task}/details')
    assert review.status_code == 200
    tail_row, = review.json()['items']
    assert tail_row['attendance_period'] == {'start_date': '2026-11-26', 'end_date': '2026-12-25'}
    assert tail_row['salary_rate_explanation']['workdays'] == 3
    if scheduled:
        basis = tail['rates']['day_count_basis']
        assert (basis['mode'], basis['days'], basis['start_date'], basis['end_date']) == (
            'scheduled_days', '3', '2026-11-26', '2026-12-25')
        explanation = tail_row['salary_rate_explanation']['day_count']
        assert (explanation['mode'], explanation['days']) == ('scheduled_days', '3')
        assert Decimal(tail['rates']['fixed_tail_pay']) == Decimal('3200')
    assert tail['tax_basis']['period'] == tail['insurance']['period'] == DEC
    assert tail['tax_basis']['employment']['months'] == 2  # 10月、11月在职
    assert (await trial(s, DEC)).status_code == 200
    assert await amounts(s, tail_task) == tail
    response = await lock(s, tail_task)
    assert response.status_code == 200, response.text
    assert (await lock(s, tail_task)).json()['idempotent']
    assert (await trial(s, NOV)).status_code in (404, 409)
    assert await amounts(s, s.tids[0]) == locked_first


@pytest.mark.asyncio
async def test_missing_punch_follows_its_attendance_window_at_lock(period_case):
    s, pid = period_case
    assert (await assign(s, pid, NOV, '2026-10-26', '2026-11-25')).status_code == 200
    assert (await trial(s, NOV)).status_code == 200
    async with s.factory() as db:
        detail_id = await db.scalar(select(PayrollDetail.id).where(PayrollDetail.task_id == s.tids[0]))
    detail_url = f'{ROOT}/payroll/details/{detail_id}'
    for day, belongs_to_trial in [(date(2026, 11, 26), False), (date(2026, 10, 26), True)]:
        async with s.factory() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid,
                PunchRecord.work_date == day, PunchRecord.punch_type == 'punch_in'))
            await db.commit()
        recalculated = await s.a.post(ROOT + '/attendance/calculate', json={
            'employee_ids': [s.eid], 'start_date': str(day), 'end_date': str(day)})
        assert recalculated.status_code == 200, recalculated.text
        detail = await s.a.get(detail_url)
        assert detail.status_code == 200, detail.text
        assert detail.json()['attendance_needs_refresh'] is belongs_to_trial
    before = await amounts(s, s.tids[0])
    denied = await lock(s, s.tids[0])
    assert denied.status_code == 409 and '2026-10-26' in denied.text
    assert await amounts(s, s.tids[0]) == before


@pytest.mark.asyncio
async def test_six_explicit_rest_days_change_weight_to_fifteen_and_ten(period_case):
    """独立对照：六天改为排休，保留另二十五个排班工作日和原月薪档案。"""
    s, pid = period_case
    async with s.factory() as db:
        rest_id = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == s.eid, ShiftSchedule.work_date == date(2026, 11, 27)))
    first = date(2026, 10, 26)
    result = await s.a.post(ROOT + '/attendance/schedule/assign', json={'items': [
        {'employee_id': s.eid, 'work_date': (first + timedelta(days=i)).isoformat(), 'shift_id': rest_id}
        for i in range(6)]})
    assert result.status_code == 200, result.text
    recalc = await s.a.post(ROOT + '/attendance/calculate', json={
        'employee_ids': [s.eid], 'start_date': str(first), 'end_date': '2026-10-31'})
    assert recalc.status_code == 200, recalc.text
    assert (await assign(s, pid, NOV, '2026-10-26', '2026-11-25')).status_code == 200
    response = await trial(s, NOV)
    assert response.status_code == 200, response.text
    result = await amounts(s, s.tids[0])
    assert [row['workdays'] for row in result['rates']['segments']] == [15, 10]
    assert result['lines']['BASE'] == Decimal('12180.00')

@pytest.mark.asyncio
async def test_published_period_and_rates_match_trial_for_hr_and_employee(period_case):
    s, pid = period_case
    dates = {'start_date': '2026-10-26', 'end_date': '2026-11-25'}
    assert (await assign(s, pid, NOV, dates['start_date'], dates['end_date'])).status_code == 200
    response = await trial(s, NOV)
    assert response.status_code == 200
    task_id = response.json()['task_id']
    task_url = f'{ROOT}/payroll/tasks/{task_id}'
    review = await s.a.get(task_url + '/details')
    assert review.status_code == 200
    row, = review.json()['items']
    assert row['attendance_period'] == dates and row['payslip_issued'] is False
    explanation = row['salary_rate_explanation']
    assert [part['workdays'] for part in explanation['segments']] == [21, 10]
    detail_url = f"{ROOT}/payroll/details/{row['id']}"
    detail = await s.a.get(detail_url)
    assert detail.status_code == 200 and detail.json()['attendance_period'] == dates
    assert detail.json()['salary_rate_explanation'] == explanation
    assert (await lock(s, task_id)).status_code == 200
    locked_review = await s.a.get(task_url + '/details')
    assert locked_review.status_code == 200 and locked_review.json()['items'][0]['payslip_issued'] is False
    assert (await s.a.post(task_url + '/issue-payslips', json={})).status_code == 200
    issued_review = await s.a.get(task_url + '/details')
    assert issued_review.status_code == 200 and issued_review.json()['items'][0]['payslip_issued'] is True
    assert issued_review.json()['read_token'] != locked_review.json()['read_token']

    assert (await patch_user(s.a, s.uid, {'employee_id': s.eid})).status_code == 200
    try:
        employee = await role_login(s, ['portal:access'], {})
        listing = await employee.get(f'{ROOT}/payroll/my/payslips')
        assert listing.status_code == 200
        slip, = listing.json()
        assert slip['detail_id'] == row['id'] and slip['attendance_period'] == dates
        own = await employee.get(f"{ROOT}/payroll/my/payslips/{row['id']}")
        assert own.status_code == 200 and own.json()['attendance_period'] == dates
        assert own.json()['salary_rate_explanation'] == explanation
        receipt_url = f"{ROOT}/payroll/my/payslips/{row['id']}/acknowledge"
        reread = await employee.get(f'{ROOT}/payroll/my/payslips')
        assert reread.status_code == 200 and reread.json()[0]['acknowledged'] is False
        receipt = await employee.post(receipt_url, json={})
        assert receipt.status_code == 200 and receipt.json()['acknowledged'] is True
        reread = await employee.get(f'{ROOT}/payroll/my/payslips')
        assert reread.status_code == 200 and reread.json()[0]['acknowledged'] is True
        assert (await employee.get(task_url + '/details')).status_code == 403

        restricted = await role_login(s, ['payroll:read'], {})
        review = await restricted.get(task_url + '/details')
        assert review.status_code == 200
        hidden, = review.json()['items']
        assert hidden['attendance_period'] == dates and hidden['gross_pay'] == '***'
        assert all(part['monthly'] == '***' for part in hidden['salary_rate_explanation']['segments'])
    finally:
        assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200

@pytest.mark.asyncio
@pytest.mark.parametrize('second_batch', [False, True])
async def test_simultaneous_single_and_batch_issue_one_payslip(period_case, second_batch):
    s, pid = period_case
    assert (await assign(s, pid, NOV, '2026-10-26', '2026-11-25')).status_code == 200
    response = await trial(s, NOV)
    assert response.status_code == 200
    task_id = response.json()['task_id']
    assert (await lock(s, task_id)).status_code == 200
    listing = await s.a.get(f'{ROOT}/payroll/tasks/{task_id}/details')
    assert listing.status_code == 200
    row, = listing.json()['items']
    single = f"{ROOT}/payroll/details/{row['id']}/payslip"
    batch = f'{ROOT}/payroll/tasks/{task_id}/issue-payslips'
    first, second = await asyncio.gather(s.a.post(single, json={}), s.b.post(batch if second_batch else single, json={}))
    assert first.status_code == 201 and second.status_code == (200 if second_batch else 201)
    new_count = int(not first.json()['already_issued'])
    new_count += second.json()['issued'] if second_batch else int(not second.json()['already_issued'])
    assert new_count == 1
    async with s.factory() as db:
        issues = (await db.scalars(select(PayslipIssue.id).where(PayslipIssue.detail_id == row['id']))).all()
    assert issues == [first.json()['payslip_id']]
