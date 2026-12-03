"""当前输入核对及月报保护，仅在服务器隔离数据库执行。"""
from datetime import date
from sqlalchemy import select, delete
import pytest
import pytest_asyncio
from tests.test_attendance_freshness import basis, concurrent_basis
from tests.test_hs01_extension import expanded
from tests.test_hs01_scope import sample
from tests.test_request_contract import concurrent_requests
from tests.test_hs02_sessions import accounts
from app.models.attendance import AttendanceShift, DailyAttendance, LeaveRecord, AttendanceMonthSummary, ShiftSchedule, PunchRecord
from app.models.system import Employee


async def pending(s):
    r=await s.client.get('/api/v1/attendance/recalculation-status',params={'start_date':'2026-10-01','end_date':'2026-10-31','employee_id':s.eid})
    assert r.status_code==200,r.text
    return r.json()


async def shift_body(s):
    shift=await s.db.get(AttendanceShift,s.shiftid)
    return {'code':shift.code,'name':shift.name,'start_minute':540,'end_minute':1080,
            'break_start_minute':720,'break_end_minute':780,'late_tolerance_minutes':0,'early_tolerance_minutes':0}


@pytest.mark.asyncio
async def test_schedule_clear_and_identical_restore_and_cycle_are_detected(basis):
    s=basis;await s.recalc();assert (await pending(s))['pending_count']==0
    r=await s.client.delete('/api/v1/attendance/schedule',params={'employee_id':s.eid,'start_date':'2026-10-21','end_date':'2026-10-21'});assert r.status_code==200
    assert (await pending(s))['pending_count']==1
    assert (await s.calc()).status_code==409
    r=await s.client.post('/api/v1/attendance/schedule/assign',json={'items':[{'employee_id':s.eid,'work_date':'2026-10-21','shift_id':s.shiftid}]});assert r.status_code==200
    assert (await pending(s))['pending_count']==0
    body=await shift_body(s);body.update(code='REST-'+str(s.eid),name='演示休息班',shift_kind='rest')
    r=await s.client.post('/api/v1/attendance/shifts',json=body);assert r.status_code==201,r.text;rest=r.json()['id']
    r=await s.client.post('/api/v1/attendance/schedule/cycle',json={'employee_ids':[s.eid],'anchor_date':'2026-10-21','end_date':'2026-10-21','pattern':[rest]});assert r.status_code==200
    assert (await pending(s))['pending_count']==1
    assert (await s.recalc('2026-10-21','2026-10-21')).status_code==200
    assert (await pending(s))['pending_count']==0


@pytest.mark.asyncio
async def test_shift_real_change_stales_assigned_dates_but_name_does_not(basis):
    s=basis;await s.recalc();body=await shift_body(s);body['name']='仅改显示名称'
    assert (await s.client.put(f'/api/v1/attendance/shifts/{s.shiftid}',json=body)).status_code==200
    assert (await pending(s))['pending_count']==0
    body['late_tolerance_minutes']=5
    assert (await s.client.put(f'/api/v1/attendance/shifts/{s.shiftid}',json=body)).status_code==200
    assert (await pending(s))['pending_count']==31
    assert (await s.client.delete(f'/api/v1/attendance/shifts/{s.shiftid}')).status_code==200
    assert (await s.recalc()).status_code==404


@pytest.mark.asyncio
async def test_holiday_and_same_kind_retry_and_name_only_change(basis):
    s=basis;await s.recalc()
    body={'items':[{'holiday_date':'2026-10-21','kind':'holiday','name':'演示节日'}]}
    assert (await s.client.post('/api/v1/attendance/holidays',json=body)).status_code==200
    assert (await pending(s))['pending_count']==1
    await s.recalc('2026-10-21','2026-10-21');assert (await pending(s))['pending_count']==0
    body['items'][0]['name']='仅改节日说明'
    assert (await s.client.post('/api/v1/attendance/holidays',json=body)).status_code==200
    assert (await pending(s))['pending_count']==0


def punch_body(number, day='2026-10-21'):
    return {'source_system':'INPUT-DEMO','client_batch_no':'input-'+str(number),'mapping_version':'v1',
            'records':[{'external_id':'input-in-'+str(number),'employee_no':number,'work_date':day,'punch_minute':'09:00','punch_type':'punch_in'},
                       {'external_id':'input-out-'+str(number),'employee_no':number,'work_date':day,'punch_minute':'18:00','punch_type':'punch_out'}]}


@pytest.mark.asyncio
async def test_import_new_rows_stales_one_day_but_duplicate_batch_stays_current(basis):
    s=basis;await s.recalc();number=(await s.db.get(Employee,s.eid)).employee_no;body=punch_body(number)
    r=await s.client.post('/api/v1/attendance/import/punches',json=body);assert r.status_code==200,r.text
    assert (await pending(s))['pending_count']==1
    assert (await s.calc()).status_code==409
    await s.recalc('2026-10-21','2026-10-21');assert (await pending(s))['pending_count']==0
    r=await s.client.post('/api/v1/attendance/import/punches',json=body);assert r.status_code==200 and r.json()['status']=='duplicate'
    body['client_batch_no']+='-another'
    r=await s.client.post('/api/v1/attendance/import/punches',json=body);assert r.status_code==200 and r.json()['success_rows']==0
    assert (await pending(s))['pending_count']==0


async def own_month_only(s):
    await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id!=s.eid))
    await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id!=s.eid))
    await s.db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id!=s.eid))
    await s.db.execute(delete(LeaveRecord).where(LeaveRecord.employee_id!=s.eid))
    await s.db.execute(delete(AttendanceMonthSummary))
    await s.db.commit()


async def report(s):
    r=await s.client.get('/api/v1/attendance/monthly-report?period=2026-10');assert r.status_code==200,r.text
    return next(x for x in r.json()['items'] if x['employee_id']==s.eid)


@pytest.mark.asyncio
async def test_month_report_refuses_stale_and_requires_refresh_after_recalc(basis):
    s=basis;await own_month_only(s);await s.recalc()
    r=await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={});assert r.status_code==200,r.text
    initial=await report(s);assert not initial['needs_refresh'] and initial['actual_days']==0
    number=(await s.db.get(Employee,s.eid)).employee_no
    assert (await s.client.post('/api/v1/attendance/import/punches',json=punch_body(number))).status_code==200
    stale=await report(s)
    assert stale['needs_refresh'] and stale['refresh_message'].endswith('再刷新考勤月报')
    r=await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={});assert r.status_code==409,r.text
    assert r.json()['code']=='MONTHLY_ATTENDANCE_NOT_CURRENT'
    assert r.json()['message']==stale['refresh_message']
    assert (await report(s))['actual_days']==0
    await s.recalc('2026-10-21','2026-10-21')
    assert (await report(s))['needs_refresh']
    r=await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={});assert r.status_code==200
    final=await report(s);assert not final['needs_refresh'] and final['actual_days']==1


@pytest.mark.asyncio
async def test_legacy_month_and_missing_day_fail_closed(basis):
    s=basis;await own_month_only(s);await s.recalc()
    s.db.add(AttendanceMonthSummary(employee_id=s.eid,period='2026-10',actual_days=9));await s.db.commit()
    assert (await report(s))['needs_refresh']
    await s.db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,10,22)));await s.db.commit()
    r=await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={});assert r.status_code==409
    assert (await report(s))['actual_days']==9


@pytest_asyncio.fixture
async def input_concurrent(concurrent_basis):
    from app.models.attendance import AttendanceImportBatch, PunchRecord, ShiftSchedule
    s=concurrent_basis
    async with s.original.factory() as db:number=(await db.get(Employee,s.eid)).employee_no
    try:yield s
    finally:
        async with s.original.factory() as db:
            bids=select(AttendanceImportBatch.id).where(AttendanceImportBatch.source_system=='INPUT-DEMO',AttendanceImportBatch.client_batch_no=='input-'+number)
            await db.execute(delete(PunchRecord).where(PunchRecord.import_batch_id.in_(bids)))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.id.in_(bids)))
            rids=select(AttendanceShift.id).where(AttendanceShift.code=='INPUT-REST-'+str(s.eid))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.shift_id.in_(rids)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(rids)))
            await db.commit()


@pytest.mark.asyncio
async def test_schedule_change_vs_lock_and_import_vs_recalc_serialize(input_concurrent):
    import asyncio
    from app.models.payroll import PayrollTask, PayrollDetail
    from app.services.attendance_freshness import status
    s=input_concurrent
    r=await s.admin.post('/api/v1/payroll/calculate',json={'period':'2026-11','scheme_id':s.sid,'employee_ids':[s.eid]});assert r.status_code==200,r.text;tid=r.json()['task_id']
    body={'code':'INPUT-REST-'+str(s.eid),'name':'演示休息班','start_minute':540,'end_minute':1080,'shift_kind':'rest'}
    r=await s.admin.post('/api/v1/attendance/shifts',json=body);assert r.status_code==201,r.text;rest=r.json()['id']
    changed,locked=await asyncio.gather(s.admin.post('/api/v1/attendance/schedule/assign',json={'items':[{'employee_id':s.eid,'work_date':'2026-11-03','shift_id':rest}]}),s.admin.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}))
    assert changed.status_code==200 and locked.status_code in (200,409),(changed.text,locked.text)
    async with s.original.factory() as db:
        task=await db.get(PayrollTask,tid);d=(await db.execute(select(PayrollDetail).where(PayrollDetail.task_id==tid))).scalar_one()
        assert d.net_pay==1000 and task.status==('locked' if locked.status_code==200 else 'calculated')
        number=(await db.get(Employee,s.eid)).employee_no
    body=punch_body(number,'2026-11-02')
    imported,recalced=await asyncio.gather(s.admin.post('/api/v1/attendance/import/punches',json=body),s.admin.post('/api/v1/attendance/calculate',json={'employee_ids':[s.eid],'start_date':'2026-11-02','end_date':'2026-11-02'}))
    assert imported.status_code==recalced.status_code==200,(imported.text,recalced.text)
    async with s.original.factory() as db:
        rows,dirty=await status(db,[s.eid],date(2026,11,2),date(2026,11,2))
        assert (rows[0].actual_minutes==480 and not dirty) or (rows[0].actual_minutes==0 and dirty)


@pytest.mark.asyncio
async def test_month_report_cannot_omit_employee_with_schedule_but_no_daily(basis):
    s=basis;await own_month_only(s)
    await s.db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid));await s.db.commit()
    r=await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10',json={})
    assert r.status_code==409,r.text
    assert not (await s.db.execute(select(AttendanceMonthSummary))).scalars().all()


@pytest.mark.asyncio
async def test_legacy_daily_keeps_pending_days_from_schedule_only_without_rehashing(basis, monkeypatch):
    from app.services import attendance_inputs
    from app.services.attendance_freshness import status

    s = basis
    start, end = date(2026, 10, 23), date(2026, 10, 24)
    await s.db.execute(delete(DailyAttendance).where(
        DailyAttendance.employee_id == s.eid, DailyAttendance.work_date.between(start, end)))
    s.db.add(DailyAttendance(employee_id=s.eid, work_date=start, actual_minutes=480))
    await s.db.commit()

    async def no_hash(*args, **kwargs):
        pytest.fail('旧日报缺计算依据，仍应读取有效来源日期，不需重新生成日报摘要')

    monkeypatch.setattr(attendance_inputs, 'signatures', no_hash)
    rows, pending = await status(s.db, [s.eid], start, end)
    assert [row.work_date for row in rows] == [start]
    assert pending[(s.eid, start)] == '旧考勤尚未核对计算依据，请重新计算'
    assert pending[(s.eid, end)] == '已有排班或打卡，该日期尚无考勤结果，请重新计算'
