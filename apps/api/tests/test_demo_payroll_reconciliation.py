"""同一份演示出勤和产量，分别核对计时、计件和两项合计。只用服务器隔离库。"""
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.payroll import SalaryItem
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_monthly_salary_rate_segments_flow import assign, day, lock, recalculate_attendance, statement
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_piecework import approve, line, payload, piecework_state, set_piecework_price, submit  # noqa: F401


@pytest_asyncio.fixture
async def demo_month(piecework_state):
    s = piecework_state
    made = await s.a.post('/api/v1/attendance/shifts', json={
        'code':'DEMO-' + uuid4().hex[:10], 'name':'演示休息班', 'shift_kind':'rest',
        'start_minute':0, 'end_minute':0,
    })
    assert made.status_code == 201, made.text
    rest = made.json()['id']
    try:
        weekends = [n for n in range(1, 31) if day(n).weekday() >= 5]
        await assign(s, [(n, rest) for n in weekends])
        async with s.factory() as db:
            punches = await db.scalars(select(PunchRecord).where(PunchRecord.employee_id == s.eid))
            for punch in punches:
                if punch.work_date.day in weekends:
                    await db.delete(punch)
                elif punch.work_date.day == 30 and punch.punch_type == 'punch_out':
                    punch.punch_minute = 14 * 60
            await db.commit()
        await recalculate_attendance(s)
        async with s.factory() as db:
            actual = list(await db.scalars(select(DailyAttendance.actual_minutes)
                                          .where(DailyAttendance.employee_id == s.eid)))
            assert sorted(actual) == [0] * 9 + [240] + [480] * 20
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                          DailyAttendance.shift_id == rest))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,
                                                        ShiftSchedule.shift_id == rest))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id == rest))
            await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,gross,tax,net', [
    ('hourly', '5740', '4.20', '5135.80'),
    ('piece', '4400', '0', '3800'),
    ('mixed', '10140', '136.20', '9403.80'),
])
async def test_demo_wages_from_punches_and_reviewed_output(demo_month, kind, gross, tax, net):
    s = demo_month
    async with s.factory() as db:
        items = {item.code:item for item in await db.scalars(select(SalaryItem)
                 .where(SalaryItem.scheme_id == s.schemes[0]))}
        if kind == 'piece':
            await db.delete(items['BASE'])
        else:
            items['BASE'].name = '按实出勤计时'
            items['BASE'].formula = 'actual_minutes / 60 * 35'
        if kind == 'hourly':
            await db.delete(items['PIECE'])
        await db.commit()

    if kind != 'hourly':
        await set_piecework_price(s, '3.50', employee_id=s.eid)
        await set_piecework_price(s, '4', project='第二种工序', employee_id=s.eid)
        rows = [line('1200', '3.50'), line('50', '4', '第二种工序')]
        version = await submit(s, payload(s, rows=rows))
        assert (await approve(s, version)).status_code == 200
    result = await s.retrial(0)
    assert result.status_code == 200, result.text
    draft = await statement(s)
    fields = ['gross_pay', 'si_employee', 'hf_employee', 'tax', 'net_pay']
    expected = [Decimal(value) for value in [gross, '500', '100', tax, net]]
    assert [draft['detail'][field] for field in fields] == expected
    earnings = {key:row['amount'] for key,row in draft['lines'].items() if key in ('BASE','PIECE')}
    wanted = {}
    if kind != 'piece':
        wanted['BASE'] = Decimal('5740')
    if kind != 'hourly':
        wanted['PIECE'] = Decimal('4400')
    assert earnings == wanted
    assert (await lock(s)).status_code == 200
    finalized = await statement(s)
    assert finalized['detail']['status'] == 'locked'
    assert [finalized['detail'][field] for field in fields] == expected
