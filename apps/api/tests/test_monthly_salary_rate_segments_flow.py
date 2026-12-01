"""排班日数加权月薪、加班发生日基数及锁定工资；仅在服务器隔离库执行。"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendanceChange, AttendanceShift, DailyAttendance, LeaveRecord, PunchRecord, ShiftSchedule
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem, TaxLedger
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


ROOT = '/api/v1'
WORK_DAYS = {2, 3, 16, 17, 18}


def day(number):
    return date(2026, 11, number)


async def save_salary(s, number, amount):
    path = f'{ROOT}/hr/employees/{s.eid}/salary-profile'
    read = await s.a.get(path + 's')
    assert read.status_code == 200
    result = await s.a.put(path, json={'effective_from': day(number).isoformat(), 'monthly_salary': amount,
                                      'expected_configuration_token': read.json()['configuration_token']})
    assert result.status_code == 200


async def recalculate_attendance(s):
    result = await s.a.post(ROOT + '/attendance/calculate', json={
        'employee_ids': [s.eid], 'start_date': day(1).isoformat(), 'end_date': day(30).isoformat()})
    assert result.status_code == 200


async def assign(s, items):
    result = await s.a.post(ROOT + '/attendance/schedule/assign', json={'items': [
        {'employee_id': s.eid, 'work_date': day(n).isoformat(), 'shift_id': shift_id} for n, shift_id in items]})
    assert result.status_code == 200


async def wage(s):
    return await s.retrial(0)


async def lock(s):
    return await s.a.post(f'{ROOT}/payroll/tasks/{s.tids[0]}/lock', json={})


async def statement(s):
    async with s.factory() as db:
        task = (await db.execute(select(PayrollTask.__table__).where(PayrollTask.id == s.tids[0]))).mappings().one()
        detail = (await db.execute(select(PayrollDetail.__table__).where(
            PayrollDetail.task_id == task['id'], PayrollDetail.employee_id == s.eid))).mappings().one()
        items = (await db.execute(select(PayrollDetailItem.__table__).where(
            PayrollDetailItem.detail_id == detail['id']))).mappings().all()
        tax = (await db.execute(select(TaxLedger.__table__).where(TaxLedger.employee_id == s.eid))).mappings().all()
        return {'task': dict(task), 'detail': dict(detail), 'lines': {r['item_code']:dict(r) for r in items},
                'tax': [dict(r) for r in tax]}


async def verify_pay(s, base, overtime):
    state = await statement(s)
    assert state['lines']['BASE']['amount'] == Decimal(base)
    assert state['lines']['WORK_OT']['amount'] == Decimal(overtime)
    assert state['detail']['gross_pay'] == Decimal(base) + Decimal(overtime)
    return state


@pytest_asyncio.fixture
async def rates_case(payroll_transactions):
    s = payroll_transactions
    added = []
    try:
        for kind, start, end in [('rest', 0, 0), ('fixed', 540, 780)]:
            made = await s.a.post(ROOT + '/attendance/shifts', json={
                'code': 'RATE-' + uuid4().hex[:10], 'name': '休息班' if kind == 'rest' else '四小时短班',
                'shift_kind': kind, 'start_minute': start, 'end_minute': end})
            assert made.status_code == 201
            added.append(made.json()['id'])
        s.rest, short = added
        await assign(s, [(n, s.rest) for n in range(1,31) if n not in WORK_DAYS] + [(17, short)])
        # 原始卡只保留实际出勤日期；2日和16日各延后一小时，17日13时结束短班，18日全天请假。
        async with s.factory() as db:
            punches = list((await db.scalars(select(PunchRecord).where(PunchRecord.employee_id == s.eid))).all())
            for punch in punches:
                n = punch.work_date.day
                if n not in WORK_DAYS or n == 18:
                    await db.delete(punch)
                elif punch.punch_type == 'punch_out':
                    if n in (2,16):
                        punch.punch_minute = 1140
                    elif n == 17:
                        punch.punch_minute = 780
            db.add(SalaryItem(scheme_id=s.schemes[0], code='WORK_OT', name='工作日加班费',
                              formula='workday_ot_pay', item_type='income'))
            await db.commit()
        leave = await s.a.post(ROOT + '/attendance/leaves', json={
            'employee_id': s.eid, 'leave_type': 'personal', 'start_date': day(18).isoformat(),
            'end_date': day(18).isoformat(), 'leave_days': 1, 'reason': '合成调薪排班核对'})
        assert leave.status_code == 201
        await recalculate_attendance(s)
        async with s.factory() as db:
            rows = {r.work_date.day:r for r in (await db.scalars(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.eid))).all()}
            assert len(rows) == 30 and rows[17].standard_minutes == 240
            assert rows[18].leave_minutes == 480 and rows[18].actual_minutes == 0
            assert {n:r.workday_ot_minutes for n,r in rows.items() if r.workday_ot_minutes} == {2:60,16:60}
            assert all(r.restday_ot_minutes == r.holiday_ot_minutes == 0 for r in rows.values())
        await save_salary(s, 1, '8700')
        yield s
    finally:
        async with s.factory() as db:
            leave_ids = select(LeaveRecord.id).where(LeaveRecord.employee_id == s.eid)
            await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id == s.eid,
                                                            AttendanceChange.leave_record_id.in_(leave_ids)))
            await db.execute(delete(LeaveRecord).where(LeaveRecord.employee_id == s.eid))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                           DailyAttendance.shift_id.in_(added)))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                                                         ShiftSchedule.shift_id.in_(added)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(added)))
            await db.commit()


@pytest.mark.asyncio
async def test_real_payroll_uses_scheduled_days_for_base_and_each_overtime_date_for_rate(rates_case):
    s = rates_case
    await save_salary(s, 16, '17400')
    result = await wage(s)
    assert result.status_code == 200
    # (8700×2 + 17400×3) ÷ 5 = 13920。旧标准1小时75，新标准1小时150。
    await verify_pay(s, '13920', '225')
    assert (await lock(s)).status_code == 200
    locked = await verify_pay(s, '13920', '225')
    assert locked['task']['status'] == 'locked' and locked['tax']


@pytest.mark.asyncio
async def test_new_rate_after_trial_requires_recalculation_before_salary_lock(rates_case):
    s = rates_case
    assert (await wage(s)).status_code == 200
    first = await verify_pay(s, '8700', '150')
    await save_salary(s, 16, '17400')
    denied = await lock(s)
    assert denied.status_code == 409
    assert await statement(s) == first
    assert (await wage(s)).status_code == 200
    await verify_pay(s, '13920', '225')
    assert (await lock(s)).status_code == 200


@pytest.mark.asyncio
async def test_new_salary_profile_keeps_already_locked_wage_items_and_tax(rates_case):
    s = rates_case
    assert (await wage(s)).status_code == 200
    assert (await lock(s)).status_code == 200
    original = await verify_pay(s, '8700', '150')
    await save_salary(s, 16, '17400')
    assert (await wage(s)).status_code in (404,409)
    assert await statement(s) == original


@pytest.mark.asyncio
async def test_missing_roster_day_blocks_split_salary_until_hr_assigns_actual_rest(rates_case):
    s = rates_case
    await save_salary(s, 16, '17400')
    clear = await s.a.delete(ROOT + '/attendance/schedule', params={
        'employee_id': s.eid, 'start_date': day(8).isoformat(), 'end_date': day(8).isoformat()})
    assert clear.status_code == 200
    before = await statement(s)
    rejected = await wage(s)
    assert rejected.status_code in (404,409)
    assert await statement(s) == before
    await assign(s, [(8, s.rest)])
    await recalculate_attendance(s)
    assert (await wage(s)).status_code == 200
    await verify_pay(s, '13920', '225')


@pytest.mark.asyncio
async def test_full_month_explicit_rest_with_two_rates_needs_hr_review(rates_case):
    s = rates_case
    await save_salary(s, 16, '17400')
    async with s.factory() as db:
        await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid))
        await db.commit()
    # 先按正常流程取消这笔假，保证这项检查只考察全月排休。
    async with s.factory() as db:
        leave_id = await db.scalar(select(LeaveRecord.id).where(LeaveRecord.employee_id == s.eid))
    cancel = await s.a.patch(f'{ROOT}/attendance/leaves/{leave_id}', json={'status':'cancelled'})
    assert cancel.status_code == 200
    await assign(s, [(n, s.rest) for n in WORK_DAYS])
    await recalculate_attendance(s)
    before = await statement(s)
    rejected = await wage(s)
    assert rejected.status_code in (404,409)
    assert await statement(s) == before
