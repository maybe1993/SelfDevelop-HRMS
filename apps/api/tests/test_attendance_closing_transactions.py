"""核定与人员日期修改的独立事务等待，仅在服务器隔离数据库运行。"""
import asyncio
from copy import deepcopy
from datetime import date,datetime,timezone
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select,delete,text,update
from app.models.system import User,Employee
from app.models.attendance import DailyAttendance
from app.models.attendance_lock import AttendanceLock,AttendanceLockEvent
from app.services.attendance_freshness import snapshot,AttendanceInputError
from tests.test_request_contract import concurrent_requests,accounts
from tests.test_overtime_transactions import observe_wait

BASE='/api/v1/attendance/settings/period-locks'
DAY=date(2026,11,2)


@pytest_asyncio.fixture
async def closing_transactions(concurrent_requests):
    s=concurrent_requests;admin,login=await s.login(is_admin=True);assert login.status_code==200
    async with s.factory() as db:
        eid=(await db.get(User,s.uid)).employee_id
    body=dict(employee_ids=[eid],start_date=str(DAY),end_date=str(DAY))
    r=await admin.post('/api/v1/attendance/calculate',json=body);assert r.status_code==200,r.text
    preview=await admin.post(BASE+'/preview',json=body);assert preview.status_code==200 and preview.json()['complete'],preview.text
    name='并发核定-'+uuid4().hex
    s.closing_admin=admin;s.closing_eid=eid
    s.closing_body=body|dict(name=name,reason='独立事务核对',preview_token=preview.json()['preview_token'])
    try:yield s
    finally:
        async with s.factory() as db:
            ids=select(AttendanceLock.id).where(AttendanceLock.name==name)
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(ids)))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.name==name))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==eid))
            await db.commit()


@pytest.mark.asyncio
async def test_employee_date_commits_first_then_old_confirmation_refuses(closing_transactions):
    s=closing_transactions
    async with s.factory() as db:
        row=await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.closing_eid))
        before=deepcopy({c.name:getattr(row,c.name) for c in row.__table__.columns})
    async with s.factory() as holder:
        person=await holder.scalar(select(Employee).where(Employee.id==s.closing_eid).with_for_update())
        person.leave_date=datetime(2026,11,1,tzinfo=timezone.utc);await holder.flush()
        pid=await holder.scalar(text('select pg_backend_pid()'))
        confirming=asyncio.create_task(s.closing_admin.post(BASE,json=s.closing_body))
        try:await observe_wait(s,pid)
        finally:await holder.commit()
        response=await asyncio.wait_for(confirming,15)
    assert response.status_code==409,response.text
    async with s.factory() as db:
        row=await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.closing_eid))
        assert before=={c.name:getattr(row,c.name) for c in row.__table__.columns}
        assert await db.scalar(select(AttendanceLock.id).where(AttendanceLock.name==s.closing_body['name'])) is None


@pytest.mark.asyncio
async def test_confirmation_saves_first_then_personnel_change_requires_review(closing_transactions,monkeypatch):
    s=closing_transactions
    from app.services import attendance_closing_execution as service
    original=service.confirm;entered=asyncio.Event();release=asyncio.Event();pid=[]
    async def hold(db,*args):
        await original(db,*args);pid.append(await db.scalar(text('select pg_backend_pid()')))
        entered.set();await release.wait()
    monkeypatch.setattr(service,'confirm',hold)
    confirming=asyncio.create_task(s.closing_admin.post(BASE,json=s.closing_body));writer=None
    async def change():
        async with s.factory() as db:
            await db.execute(update(Employee).where(Employee.id==s.closing_eid).values(
                hire_date=datetime(2026,11,3,tzinfo=timezone.utc)))
            await db.commit()
    try:
        await asyncio.wait_for(entered.wait(),15)
        writer=asyncio.create_task(change());await observe_wait(s,pid[0])
    finally:
        release.set()
        results=await asyncio.wait_for(asyncio.gather(*(t for t in (confirming,writer) if t is not None),return_exceptions=True),20)
    assert results[0].status_code==201,results[0].text
    assert len(results)==2 and results[1] is None
    async with s.factory() as db:
        with pytest.raises(AttendanceInputError,match='人员资料'):
            await snapshot(db,s.closing_eid,DAY,DAY)
        row=await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.closing_eid))
        assert row.closing_result['absent_minutes']==480 and row.actual_minutes==0
