"""HR 指定工资月份、角色分工和跨年结清均在真实服务器临时库核对。"""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.api.payroll_attendance_periods import READ, WRITE
from app.models.attendance import AttendancePeriod
from app.models.payroll_attendance_period import PayrollAttendancePeriod as Assignment
from app.models.system import Employee, Permission, RolePermission
from app.services.payroll_attendance_periods import attendance_windows, statement_dates
from app.services.payroll_tax_settlement import months_for_payment
from app.services.piecework import PieceworkError, check_employment
from tests.test_hs02_sessions import accounts  # noqa: F401

URL = '/api/v1/payroll/attendance-periods'
MONTH = '2027-01'


@pytest_asyncio.fixture
async def scenario(accounts):
    s = accounts
    tag = uuid4().hex[:10]
    async with s.factory() as db:
        period = AttendancePeriod(name='跨月核对'+tag,start_day=26,end_day=56,cross_month=True,scope_type='all',status='active')
        employees = [Employee(employee_no=tag+str(i),name='合成员工'+str(i),status='active',
            hire_date=datetime(2026,1,1,tzinfo=timezone.utc)) for i in range(2)]
        db.add_all([period,*employees])
        await db.flush()
        s.ids = [emp.id for emp in employees]
        s.pid = period.id
        await db.commit()
    s.body = dict(employee_ids=s.ids[:1],period_id=s.pid,pay_month=MONTH,
                  start_date='2026-12-26',end_date='2027-01-25')
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(Assignment).where(Assignment.employee_id.in_(s.ids)))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id==s.pid))
            await db.execute(delete(Employee).where(Employee.id.in_(s.ids)))
            await db.commit()


@pytest.mark.asyncio
async def test_assignment_history_and_batch_overlap(scenario):
    s = scenario
    client, login = await s.login(is_admin=True)
    assert login.status_code == 200
    for _ in range(2):
        reply = await client.post(URL,json=s.body)
        assert reply.status_code == 200, reply.text
    rejected = await client.post(URL,json=s.body|dict(employee_ids=s.ids,pay_month='2027-02'))
    assert rejected.status_code == 409
    assert (await client.get(URL,params={'month':'2027-02'})).json() == []
    async with s.factory() as db:
        rows = (await db.scalars(select(Assignment).where(Assignment.employee_id.in_(s.ids)))).all()
        assert len(rows)==1 and rows[0].active
        windows = await attendance_windows(db,s.ids,MONTH)
        assert windows[s.ids[0]].start == date(2026,12,26)
        assert windows[s.ids[1]].start == date(2027,1,1)
        with pytest.raises(ValueError,match='需要明确'):
            await attendance_windows(db,s.ids,'2027-02')
        employee = await db.get(Employee,s.ids[0])
        employee.status='left'
        employee.leave_date=datetime(2026,12,29,tzinfo=timezone.utc)
        employee.last_pay_date=date(2026,12,29)
        assert await months_for_payment(db,employee,MONTH)==0
        check_employment(employee,MONTH,window=windows[s.ids[0]])
        with pytest.raises(PieceworkError):
            check_employment(employee,MONTH)
        assert statement_dates(SimpleNamespace(period=MONTH,attendance_period_basis=windows[s.ids[0]].basis))=={
            'start_date':'2026-12-26','end_date':'2027-01-25'}
        assert statement_dates(SimpleNamespace(period=MONTH,attendance_period_basis=None))['start_date']=='2027-01-01'


@pytest.mark.asyncio
@pytest.mark.parametrize('permission',[READ,WRITE])
async def test_assignment_roles(scenario,permission):
    s = scenario
    async with s.factory() as db:
        perm = await db.scalar(select(Permission).where(Permission.code==permission))
        if perm is None:
            perm=Permission(code=permission,name='工资考勤周期',module='payroll')
            db.add(perm)
            await db.flush()
        db.add(RolePermission(role_id=s.rid,permission_id=perm.id))
        await db.commit()
    client, login = await s.login()
    assert login.status_code==200
    assert (await client.get(URL,params={'month':MONTH})).status_code==(200 if permission==READ else 403)
    assert (await client.get(URL+'/options')).status_code==(200 if permission==WRITE else 403)
    reply=await client.post(URL,json=s.body)
    assert reply.status_code==(200 if permission==WRITE else 403), reply.text
