"""用正常登录核对人事和员工查看本期考勤；只用隔离服务器合成资料。"""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendanceMonthSummary, AttendancePeriod, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from app.models.system import Employee
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import payroll_transactions, read_state

HR = '/api/v1/attendance/payroll-month-review'
OWN = '/api/v1/my/attendance/payroll-month-review'
LOCKS = '/api/v1/attendance/settings/period-locks'


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest_asyncio.fixture
async def report_people(payroll_transactions):
    s = payroll_transactions
    stamp = uuid4().hex[:10]
    async with s.factory() as db:
        person = await db.get(Employee, s.eid)
        person.hire_date = datetime(2026, 10, 26, tzinfo=timezone.utc)
        other = Employee(employee_no='PMR-'+stamp, name='月末入职样本', status='active',
                         hire_date=datetime(2026, 11, 30, tzinfo=timezone.utc))
        period = AttendancePeriod(name='合成跨月周期'+stamp, start_day=26, end_day=56, cross_month=True,
                                  scope_type='all', status='active', is_default=False)
        db.add_all([other, period])
        await db.flush()
        s.other, s.pid = other.id, period.id
        shift = await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id == s.eid).limit(1))
        pairs = [(s.eid, date(2026, 10, 26)+timedelta(days=n)) for n in range(6)]
        pairs.append((other.id, date(2026, 11, 30)))
        for eid, day in pairs:
            db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=shift))
            for side, minute in [('punch_in',540), ('punch_out',1080)]:
                db.add(PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                                   external_id=f'{stamp}-{eid}-{day}-{side}', source_system='csv', content_hash='c'*64))
        db.add(AttendanceMonthSummary(employee_id=s.eid, period='2026-11', should_come_days=19, actual_days=17))
        await db.commit()
    s.locks=[]
    try:
        for eid, start, end in [(s.eid,'2026-10-26','2026-11-30'),(s.other,'2026-11-30','2026-11-30')]:
            ok(await s.a.post('/api/v1/attendance/calculate',json=dict(employee_ids=[eid],start_date=start,end_date=end)))
        yield s
    finally:
        ok(await patch_user(s.a, s.uid, {'clear_employee':True}))
        async with s.factory() as db:
            for model in [DailyAttendance,PunchRecord,ShiftSchedule]:
                await db.execute(delete(model).where(model.employee_id == s.other))
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(s.locks)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(s.locks)))
            await db.execute(delete(AttendanceMonthSummary).where(AttendanceMonthSummary.employee_id == s.eid))
            await db.execute(delete(PayrollAttendancePeriod).where(PayrollAttendancePeriod.employee_id == s.eid))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == s.pid))
            await db.execute(delete(Employee).where(Employee.id == s.other))
            await db.commit()


async def assign(s):
    ok(await s.a.post('/api/v1/payroll/attendance-periods', json=dict(employee_ids=[s.eid], period_id=s.pid,
        pay_month='2026-11', start_date='2026-10-26', end_date='2026-11-25')))


@pytest.mark.asyncio
async def test_cross_month_and_natural_month_closed_absence_and_scoped_self(report_people):
    s = report_people
    await assign(s)
    async with s.factory() as db:
        await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid,
            PunchRecord.work_date == date(2026,10,31), PunchRecord.punch_type == 'punch_in'))
        await db.commit()
    body = dict(start_date='2026-10-31',end_date='2026-10-31',employee_ids=[s.eid])
    ok(await s.a.post('/api/v1/attendance/calculate',json=body))
    token = ok(await s.a.post(LOCKS+'/preview',json=body))['preview_token']
    locked = ok(await s.a.post(LOCKS,json=dict(**body, preview_token=token, name='待核对缺卡', reason='已核对')),201)
    s.locks.append(locked['id'])
    before = await read_state(s)
    ok(await patch_user(s.a,s.uid,{'employee_id':s.eid}))
    hr = await role_login(s,['attendance:read'],{})
    args = dict(employee_id=s.eid,pay_month='2026-11')
    result = ok(await hr.get(HR,params=args))
    assert (result['status'],result['start_date'],result['end_date']) == ('ready','2026-10-26','2026-11-25'),result
    assert result['totals']['standard_minutes'] == 31*480 and result['totals']['actual_minutes'] == 30*480
    assert result['totals']['confirmed_absent_minutes'] == 480 and result['totals']['closing_days'] == 1
    assert result['locked_periods'] == [dict(start_date='2026-10-31',end_date='2026-10-31')]
    closed = next(d for d in result['days'] if d['locked'])
    assert (closed['source'],closed['actual_minutes'],closed['confirmed_absent_minutes']) == ('closing',0,480)
    second = ok(await hr.get(HR,params=args|dict(employee_id=s.other)))
    assert second['period_name']=='自然月' and second['start_date']=='2026-11-01'
    assert len(second['days'])==1 and second['totals']['actual_minutes']==480 and second['locked_periods']==[]
    ok(await patch_role(s.a,s.rid,{'data_scope_type':'self'}))
    limited = await role_login(s,['attendance:read'],{})
    assert ok(await limited.get(HR,params=args)) == result
    assert (await limited.get(HR,params=args|dict(employee_id=s.other))).status_code == 404
    own = await role_login(s,['portal:access'],{})
    assert ok(await own.get(OWN,params=args|dict(employee_id=s.other))) == result
    assert (await own.get(HR,params=args)).status_code == 403
    waiting = ok(await own.get(OWN,params={'pay_month':'2026-12'}))
    assert waiting['status']=='review' and waiting['totals'] is None and not waiting['days']
    assert (await own.get(OWN,params={'pay_month':'2026-13'})).status_code==422
    assert await read_state(s)==before
    async with s.factory() as db:
        stored=await db.scalar(select(AttendanceMonthSummary).where(AttendanceMonthSummary.employee_id==s.eid))
        assert (stored.should_come_days,stored.actual_days)==(19,17)


@pytest.mark.asyncio
async def test_original_locked_pay_month_retains_dates_and_stale_attendance_shows_reason(report_people):
    s=report_people
    ok(await s.retrial(0))
    ok(await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={}))
    before=await read_state(s)
    params=dict(pay_month='2026-11',employee_id=s.eid)
    locked=ok(await s.a.get(HR,params=params))
    assert locked['status']=='ready' and (locked['start_date'],locked['end_date'])==('2026-11-01','2026-11-30')
    refusal=await s.a.post('/api/v1/payroll/attendance-periods',json=dict(employee_ids=[s.eid],period_id=s.pid,
        pay_month='2026-11', start_date='2026-10-26',end_date='2026-11-25'))
    assert refusal.status_code==409 and ok(await s.a.get(HR,params=params))==locked
    async with s.factory() as db:
        row=await db.scalar(select(PunchRecord).where(PunchRecord.employee_id==s.eid,
            PunchRecord.work_date==date(2026,11,14),PunchRecord.punch_type=='punch_out'))
        row.punch_minute=1050
        await db.commit()
    review=ok(await s.a.get(HR,params=params))
    assert review['status']=='review' and '2026-11-14' in review['message'] and not review['days'] and review['totals'] is None
    assert await read_state(s)==before
