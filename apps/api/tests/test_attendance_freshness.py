"""请假变化、考勤重算与工资草稿引用，只用服务器隔离数据库。"""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
import pytest
import pytest_asyncio
from sqlalchemy import select, delete, func
from tests.test_hs01_extension import expanded
from tests.test_hs01_scope import sample
from app.models.attendance import DailyAttendance, ShiftSchedule, LeaveRecord, LeaveQuota, AttendanceChange, PunchRecord
from app.models.payroll import SalaryItem, PayrollDetail, PayrollTask, TaxLedger


def add_zero_contribution_rates(db, policy_id):
    # 这些用例仅检查考勤对工资的影响，六项缴费均明确设置为零。
    from app.models.insurance import SiPolicyRate
    for kind in ('pension','medical','unemployment','work_injury','maternity','housing'):
        db.add(SiPolicyRate(policy_id=policy_id, kind=kind, employee_rate=0, employer_rate=0,
                              base_floor=0, base_ceiling=30000))


@pytest_asyncio.fixture
async def basis(expanded):
    s=expanded; s.set_scope('company')
    eid=s.people[0].id; sid=s.scheme.id; shiftid=s.shift.id
    s.shift.break_start_minute=720; s.shift.break_end_minute=780
    add_zero_contribution_rates(s.db, s.policy.id)
    oldid=s.leaves[0].id
    # 测试旧单由正常状态接口撤销，先产生一次明确的考勤变更。
    await s.db.commit()
    r=await s.client.patch(f'/api/v1/attendance/leaves/{oldid}',json={'status':'cancelled'});assert r.status_code==200,r.text
    await s.db.execute(delete(LeaveQuota).where(LeaveQuota.employee_id==eid))
    for n in range(31):
        day=date(2026,10,1)+timedelta(days=n)
        if day!=date(2026,10,20):s.db.add(ShiftSchedule(employee_id=eid,work_date=day,shift_id=shiftid))
    item=(await s.db.execute(select(SalaryItem).where(SalaryItem.scheme_id==sid))).scalar_one()
    item.formula='1000 - leave_minutes'
    await s.db.commit()
    async def recalc(start='2026-10-01',end='2026-10-31'):
        return await s.client.post('/api/v1/attendance/calculate',json={'start_date':start,'end_date':end,'employee_ids':[eid]})
    async def calc():
        return await s.client.post('/api/v1/payroll/calculate',json={'period':'2026-10','scheme_id':sid,'employee_ids':[eid]})
    async def leave(day='2026-10-21'):
        return await s.client.post('/api/v1/attendance/leaves',json={'employee_id':eid,'leave_type':'personal','start_date':day,'end_date':day,'leave_days':1})
    # 下游approved使用正常登录；连接和会话登记须指向原sample，供原finally清理。
    yield SimpleNamespace(db=s.db,client=s.client,redis=s.redis,session_ids=s.session_ids,
                         eid=eid,sid=sid,shiftid=shiftid,recalc=recalc,calc=calc,leave=leave,
                         set_scope=s.set_scope,other=s.people[3].id)


async def detail(s,tid):
    return (await s.db.execute(select(PayrollDetail).where(PayrollDetail.task_id==tid).execution_options(populate_existing=True))).scalar_one()


async def complete_month_punches(s):
    """仅为正常工资锁定正例准备完整打卡，不改变共用缺卡夹具。"""
    for n in range(31):
        day=date(2026,10,1)+timedelta(days=n)
        s.db.add_all([PunchRecord(employee_id=s.eid,work_date=day,punch_type=side,punch_minute=minute,
            source_system='csv',external_id=f'fresh-wage-{s.eid}-{day}-{side}',content_hash='b'*64)
            for side,minute in [('punch_in',540),('punch_out',1080)]])
    await s.db.commit()


@pytest.mark.asyncio
async def test_leave_recalc_retrial_lock_and_frozen_amount(basis):
    s=basis;await complete_month_punches(s);assert (await s.recalc()).status_code==200
    r=await s.calc();assert r.status_code==200,r.text;tid=r.json()['task_id']
    d=await detail(s,tid);assert d.net_pay==1000 and d.attendance_snapshot
    initial=dict(d.attendance_snapshot)
    r=await s.leave();assert r.status_code==201,r.text;rid=r.json()['id']
    view=await s.client.get('/api/v1/attendance/recalculation-status',params={'start_date':'2026-10-01','end_date':'2026-10-31','employee_id':s.eid})
    assert view.json()['pending_count']==1 and view.json()['items'][0]['work_date']=='2026-10-21'
    portal=await s.client.get('/api/v1/my/attendance/summary?period=2026-10')
    assert portal.status_code==200 and portal.json()['pending_recalculation_days']==1
    assert next(d for d in portal.json()['days'] if d['work_date']=='2026-10-21')['needs_recalculation']
    r=await s.calc();assert r.status_code==409,r.text
    assert (await detail(s,tid)).net_pay==1000
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==409
    assert (await s.recalc('2026-10-21','2026-10-21')).status_code==200
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==409 and '重新试算' in r.json()['message']
    r=await s.calc();assert r.status_code==200,r.text
    d=await detail(s,tid);assert d.net_pay==520 and d.attendance_snapshot!=initial
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==200,r.text
    ledger=(await s.db.execute(select(TaxLedger).where(TaxLedger.employee_id==s.eid))).scalar_one();income=ledger.cumulative_income
    r=await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'cancelled'});assert r.status_code==200
    assert (await s.recalc('2026-10-21','2026-10-21')).status_code==200
    r=await s.calc();assert r.status_code==404 and '已锁定' in r.json()['message']
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==200 and r.json()['idempotent']
    assert (await detail(s,tid)).net_pay==520
    await s.db.refresh(ledger);assert ledger.cumulative_income==income


@pytest.mark.asyncio
async def test_repeat_recalc_keeps_same_reference_and_status_repeat_no_event(basis):
    s=basis;await s.recalc();r=await s.calc();assert r.status_code==200,r.text;tid=r.json()['task_id']
    before=dict((await detail(s,tid)).attendance_snapshot)
    await s.recalc();r=await s.calc();assert r.status_code==200
    assert (await detail(s,tid)).attendance_snapshot==before
    r=await s.leave();rid=r.json()['id']
    count=(await s.db.execute(select(func.count(AttendanceChange.id)))).scalar_one()
    for _ in range(2):assert (await s.client.patch(f'/api/v1/attendance/leaves/{rid}',json={'status':'approved'})).status_code==200
    assert (await s.db.execute(select(func.count(AttendanceChange.id)))).scalar_one()==count


@pytest.mark.asyncio
async def test_legacy_and_missing_month_day_refuse_salary_without_partial_write(basis):
    s=basis;r=await s.calc();assert r.status_code==409 and '重新计算' in r.json()['message']
    assert not (await s.db.execute(select(PayrollTask).where(PayrollTask.period=='2026-10'))).scalars().all()
    await s.recalc()
    await s.db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,10,30)));await s.db.commit()
    r=await s.calc();assert r.status_code==409 and '2026-10-30' in r.json()['message']
    assert not (await s.db.execute(select(PayrollTask).where(PayrollTask.period=='2026-10'))).scalars().all()


@pytest.mark.asyncio
async def test_pending_without_daily_result_is_visible_and_scoped(basis):
    s=basis;await s.recalc();await s.db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid));await s.db.commit()
    assert (await s.leave()).status_code==201
    r=await s.client.get('/api/v1/attendance/recalculation-status',params={'start_date':'2026-10-21','end_date':'2026-10-21','employee_id':s.eid})
    assert r.status_code==200 and r.json()['pending_count']==1 and '尚无考勤' in r.json()['items'][0]['message']


@pytest.mark.asyncio
async def test_legacy_draft_refuses_lock_and_direct_result_change_invalidates(basis):
    s=basis;await complete_month_punches(s);await s.recalc();r=await s.calc();tid=r.json()['task_id'];d=await detail(s,tid);saved=dict(d.attendance_snapshot)
    d.attendance_snapshot=None;await s.db.commit()
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==409 and '旧工资草稿' in r.json()['message']
    d=await detail(s,tid);d.attendance_snapshot=saved
    row=(await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,10,22)))).scalar_one();row.actual_minutes=99;await s.db.commit()
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==409 and '考勤已变化' in r.json()['message']


@pytest.mark.asyncio
async def test_night_tail_also_marks_previous_work_date(basis):
    from app.models.attendance import AttendanceShift
    s=basis;await s.recalc()
    shift=await s.db.get(AttendanceShift,s.shiftid)
    shift.start_minute=1320;shift.end_minute=420;shift.break_start_minute=120;shift.break_end_minute=180
    await s.db.commit()
    assert (await s.recalc()).status_code==200
    r=await s.client.post('/api/v1/attendance/leaves',json={'employee_id':s.eid,'leave_type':'personal','start_date':'2026-10-21','end_date':'2026-10-21','start_minute':180,'end_minute':300,'leave_days':1})
    assert r.status_code==201,r.text
    r=await s.client.get('/api/v1/attendance/recalculation-status',params={'start_date':'2026-10-19','end_date':'2026-10-22','employee_id':s.eid})
    assert [x['work_date'] for x in r.json()['items']]==['2026-10-20','2026-10-21']


@pytest.mark.asyncio
async def test_pending_scope_and_permission_follow_existing_employee_range(basis):
    s=basis;s.set_scope('self')
    r=await s.client.get('/api/v1/attendance/recalculation-status',params={'start_date':'2026-10-01','end_date':'2026-10-31'})
    assert r.status_code==200 and all(x['employee_id']==s.eid for x in r.json()['items'])
    r=await s.client.get('/api/v1/attendance/recalculation-status',params={'start_date':'2026-10-01','end_date':'2026-10-31','employee_id':s.other})
    assert r.status_code==404
    s.set_scope('self',permissions=frozenset())
    assert (await s.client.get('/api/v1/attendance/recalculation-status?start_date=2026-10-01&end_date=2026-10-31')).status_code==403


from tests.test_request_contract import concurrent_requests
from tests.test_hs02_sessions import accounts


@pytest_asyncio.fixture
async def concurrent_basis(concurrent_requests):
    from app.models.system import User
    from app.models.payroll import SalaryScheme, SalaryItem
    from app.models.hr import SalaryProfile
    from app.models.insurance import SiPolicy, EmployeeInsurance
    s=concurrent_requests;employee,_=await s.login();admin,_=await s.login(is_admin=True)
    async with s.factory() as db:
        eid=(await db.get(User,s.uid)).employee_id
        shiftid=(await db.execute(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id==eid))).scalars().first()
        for n in range(8,30):db.add(ShiftSchedule(employee_id=eid,work_date=date(2026,11,1)+timedelta(days=n),shift_id=shiftid))
        scheme=SalaryScheme(code='basis-'+str(eid),name='隔离考勤工资方案',version='v1',status='published',effective_from=date(2025,1,1));db.add(scheme);await db.flush();sid=scheme.id
        db.add(SalaryItem(scheme_id=sid,code='BASE',name='考勤联动演示',formula='1000 - leave_minutes',item_type='income',calc_order=1))
        db.add(SalaryProfile(employee_id=eid,effective_from=date(2025,1,1),monthly_salary=10000,status='active'))
        policy=SiPolicy(code='basis-'+str(eid),name='隔离零比例政策',effective_from=date(2025,1,1));db.add(policy);await db.flush();pid=policy.id
        add_zero_contribution_rates(db, pid)
        db.add(EmployeeInsurance(employee_id=eid,policy_id=pid,effective_from=date(2025,1,1),declared_base=10000,base_year=2026));await db.commit()
    r=await admin.post('/api/v1/attendance/calculate',json={'start_date':'2026-11-01','end_date':'2026-11-30','employee_ids':[eid]});assert r.status_code==200,r.text
    try:yield SimpleNamespace(original=s,employee=employee,admin=admin,eid=eid,sid=sid)
    finally:
        from app.models.payroll import PayrollDetailItem
        async with s.factory() as db:
            tids=select(PayrollTask.id).where(PayrollTask.scheme_id==sid)
            dids=select(PayrollDetail.id).where(PayrollDetail.task_id.in_(tids))
            await db.execute(delete(PayrollDetailItem).where(PayrollDetailItem.detail_id.in_(dids)))
            await db.execute(delete(PayrollDetail).where(PayrollDetail.task_id.in_(tids)))
            await db.execute(delete(PayrollTask).where(PayrollTask.scheme_id==sid))
            await db.execute(delete(TaxLedger).where(TaxLedger.employee_id==eid))
            await db.execute(delete(SalaryItem).where(SalaryItem.scheme_id==sid));await db.execute(delete(SalaryScheme).where(SalaryScheme.id==sid))
            await db.execute(delete(SalaryProfile).where(SalaryProfile.employee_id==eid))
            await db.execute(delete(EmployeeInsurance).where(EmployeeInsurance.employee_id==eid));await db.execute(delete(SiPolicy).where(SiPolicy.id==pid))
            await db.commit()


@pytest.mark.asyncio
async def test_concurrent_approval_and_payroll_lock_serialize(concurrent_basis):
    import asyncio
    from uuid import uuid4
    from tests.test_request_contract import DETAILS
    from app.models.approval import FlowNodeInstance
    s=concurrent_basis
    r=await s.admin.post('/api/v1/payroll/calculate',json={'period':'2026-11','scheme_id':s.sid,'employee_ids':[s.eid]});assert r.status_code==200,r.text;tid=r.json()['task_id']
    r=await s.employee.post('/api/v1/my/requests',json={'request_type':'leave','title':'锁定与请假并发','request_id':str(uuid4()),'detail':DETAILS['leave']});assert r.status_code==201,r.text;iid=r.json()['instance_id']
    async with s.original.factory() as db:
        nid=(await db.execute(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id==iid))).scalar_one()
    approved,locked=await asyncio.gather(s.admin.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}),s.admin.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}))
    assert approved.status_code==200 and locked.status_code in (200,409),(approved.text,locked.text)
    async with s.original.factory() as db:
        task=await db.get(PayrollTask,tid);d=(await db.execute(select(PayrollDetail).where(PayrollDetail.task_id==tid))).scalar_one()
        assert d.net_pay==1000 and task.status==('locked' if locked.status_code==200 else 'calculated')
        assert (await db.execute(select(func.count(AttendanceChange.id)).where(AttendanceChange.employee_id==s.eid))).scalar_one()==1


@pytest.mark.asyncio
async def test_concurrent_recalc_and_approval_never_marks_old_result_current(concurrent_basis):
    import asyncio
    from uuid import uuid4
    from tests.test_request_contract import DETAILS
    from app.models.approval import FlowNodeInstance
    from app.services.attendance_freshness import status
    s=concurrent_basis
    r=await s.employee.post('/api/v1/my/requests',json={'request_type':'leave','title':'重算与批准并发','request_id':str(uuid4()),'detail':DETAILS['leave']});iid=r.json()['instance_id']
    async with s.original.factory() as db:nid=(await db.execute(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id==iid))).scalar_one()
    a,b=await asyncio.gather(s.admin.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}),s.admin.post('/api/v1/attendance/calculate',json={'start_date':'2026-11-02','end_date':'2026-11-02','employee_ids':[s.eid]}))
    assert a.status_code==b.status_code==200,(a.text,b.text)
    async with s.original.factory() as db:
        rows,pending=await status(db,[s.eid],date(2026,11,2),date(2026,11,2));row=rows[0]
        assert (row.leave_minutes==480 and not pending) or (row.leave_minutes==0 and pending)
