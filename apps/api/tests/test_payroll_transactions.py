"""工资锁定：独立连接、真实数据库锁等待与失败回滚。只用隔离库。"""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.models.attendance import AttendanceShift, DailyAttendance, ShiftSchedule, PunchRecord
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem, SalaryScheme, TaxLedger
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.payroll_tax_fixtures import seed_tax_configuration
from app.models.payroll_tax_config import PayrollTaxInput,PayrollTaxPolicy


@pytest_asyncio.fixture
async def payroll_transactions(accounts):
    s = accounts
    a, ar = await s.login(is_admin=True)
    b, br = await s.login(is_admin=True)
    assert ar.status_code == br.status_code == 200
    prefix = 'PT-' + uuid4().hex[:12]
    async with s.factory() as db:
        employee = Employee(employee_no=prefix, name='工资事务合成员工', status='active',
                            hire_date=datetime(2026, 11, 1, tzinfo=timezone.utc))
        shift = AttendanceShift(code=prefix, name='事务核对八小时班', start_minute=540,
                                end_minute=1080, break_start_minute=720, break_end_minute=780, status='active')
        db.add_all([employee, shift]); await db.flush()
        eid, shiftid = employee.id, shift.id
        db.add(SalaryProfile(employee_id=eid, effective_from=date(2026, 1, 1), monthly_salary=D('100000'), status='active'))
        policy=SiPolicy(code=prefix,name='合成参保政策',effective_from=date(2026,1,1),status='active')
        db.add(policy);await db.flush();policyid=policy.id
        for kind in ['pension','medical','unemployment','work_injury','maternity','housing']:
            db.add(SiPolicyRate(policy_id=policyid,kind=kind,employee_rate=D('.01'),employer_rate=D('.01'),base_floor=D('1000'),base_ceiling=D('30000')))
        db.add(EmployeeInsurance(employee_id=eid,policy_id=policyid,effective_from=date(2026,1,1),declared_base=D('10000'),base_year=2026,status='active'))
        for n in range(30):
            day=date(2026,11,1)+timedelta(days=n)
            db.add(ShiftSchedule(employee_id=eid, work_date=day, shift_id=shiftid))
            # 本夹具验证正常发薪和税务事务，不以未核定缺卡充当正常出勤。
            db.add_all([PunchRecord(employee_id=eid,work_date=day,punch_type=side,punch_minute=minute,
                source_system='csv',external_id=f'{prefix}-{day}-{side}',content_hash='a'*64)
                for side,minute in [('punch_in',540),('punch_out',1080)]])
        schemes = []
        for i, amount in enumerate(['100000', '120000']):
            scheme = SalaryScheme(code=prefix+str(i), name='工资事务核对方案', status='published',
                                  version='v1', effective_from=date(2026, 1, 1))
            db.add(scheme); await db.flush(); schemes.append(scheme.id)
            db.add_all([SalaryItem(scheme_id=scheme.id, code='BASE', name='核对应发工资', formula='base_salary' if i == 0 else amount, item_type='income'),
                        SalaryItem(scheme_id=scheme.id, code='SIHF', name='个人社保公积金', formula='si_employee + hf_employee', item_type='deduction')])
        taxpolicyid=await seed_tax_configuration(db,[eid],actor=s.aid)
        await db.commit()
    s.a, s.b, s.eid, s.schemes = a, b, eid, schemes
    try:
        r = await a.post('/api/v1/attendance/calculate', json={'start_date':'2026-11-01', 'end_date':'2026-11-30', 'employee_ids':[eid]})
        assert r.status_code == 200, r.text
        s.tids = []
        for sid in schemes:
            r = await a.post('/api/v1/payroll/calculate', json={'period':'2026-11', 'scheme_id':sid, 'employee_ids':[eid]})
            assert r.status_code == 200, r.text
            s.tids.append(r.json()['task_id'])
        s.retrial = lambda idx: a.post('/api/v1/payroll/calculate',json={'period':'2026-11','scheme_id':schemes[idx],'employee_ids':[eid]})
        yield s
    finally:
        async with s.factory() as db:
            tasks = select(PayrollTask.id).where(PayrollTask.scheme_id.in_(schemes))
            details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(tasks))
            await db.execute(delete(PayrollDetailItem).where(PayrollDetailItem.detail_id.in_(details)))
            await db.execute(delete(PayrollDetail).where(PayrollDetail.task_id.in_(tasks)))
            await db.execute(delete(PayrollTask).where(PayrollTask.scheme_id.in_(schemes)))
            await db.execute(delete(SalaryItem).where(SalaryItem.scheme_id.in_(schemes)))
            await db.execute(delete(SalaryScheme).where(SalaryScheme.id.in_(schemes)))
            await db.execute(delete(TaxLedger).where(TaxLedger.employee_id==eid))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==eid))
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id==eid))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==eid))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id==shiftid))
            await db.execute(delete(SalaryProfile).where(SalaryProfile.employee_id==eid))
            await db.execute(delete(EmployeeInsurance).where(EmployeeInsurance.employee_id==eid))
            await db.execute(delete(SiPolicyRate).where(SiPolicyRate.policy_id==policyid))
            await db.execute(delete(SiPolicy).where(SiPolicy.id==policyid))
            await db.execute(delete(PayrollTaxInput).where(PayrollTaxInput.employee_id==eid))
            await db.execute(delete(PayrollTaxPolicy).where(PayrollTaxPolicy.id==taxpolicyid))
            await db.execute(delete(Employee).where(Employee.id==eid)); await db.commit()


async def read_state(s):
    async with s.factory() as db:
        rows = (await db.execute(select(PayrollDetail).where(PayrollDetail.task_id.in_(s.tids)).order_by(PayrollDetail.task_id))).scalars().all()
        ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id==s.eid))).scalar_one_or_none()
        tasks = (await db.execute(select(PayrollTask).where(PayrollTask.id.in_(s.tids)).order_by(PayrollTask.id))).scalars().all()
        return dict(tasks=[dict(id=t.id,status=t.status,locked_at=str(t.locked_at),lock_actor=t.locked_by_user_id,lock_login=t.locked_by_login) for t in tasks],
                    details=[dict(task_id=d.task_id, status=d.status, gross=str(d.gross_pay), tax=str(d.tax),
                                 net=str(d.net_pay), si=str(d.si_employee),hf=str(d.hf_employee),snapshot=d.attendance_snapshot) for d in rows],
                    ledger=None if ledger is None else dict(income=str(ledger.cumulative_income),
                        tax=str(ledger.cumulative_tax_paid), deduction=str(ledger.cumulative_special_deduction),
                        months=ledger.months_paid, version=ledger.version))


async def lock_pair(s, monkeypatch, first_id, second_id, expected=(200,200)):
    import app.api.payroll as service
    original = service._accumulate_tax_ledger
    entered, release = asyncio.Event(), asyncio.Event()
    pids = []
    async def paused(db, task, details):
        await original(db, task, details)
        if not entered.is_set():
            pids.append((await db.execute(text('SELECT pg_backend_pid()'))).scalar_one())
            entered.set(); await release.wait()
    monkeypatch.setattr(service, '_accumulate_tax_ledger', paused)
    first = asyncio.create_task(s.a.post(f'/api/v1/payroll/tasks/{first_id}/lock', json={}))
    second = None
    try:
        await asyncio.wait_for(entered.wait(), 15)
        second = asyncio.create_task(s.b.post(f'/api/v1/payroll/tasks/{second_id}/lock', json={}))
        async def observe():
            while True:
                async with s.factory() as db:
                    rows = (await db.execute(text("SELECT pid,wait_event FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND :p=ANY(pg_blocking_pids(pid))"), {'p':pids[0]})).all()
                if rows:
                    assert rows[0][0] != pids[0]
                    print(json.dumps(dict(proof='PAYROLL_POSTGRES_LOCK_WAIT', holder_pid=pids[0], waiter_pid=rows[0][0], wait_event=rows[0][1])))
                    return
                await asyncio.sleep(.02)
        await asyncio.wait_for(observe(), 15)
    finally:
        release.set()
        results = await asyncio.wait_for(asyncio.gather(*(t for t in [first, second] if t is not None), return_exceptions=True), 20)
    assert len(results)==2 and all(not isinstance(r, BaseException) for r in results),results
    assert [r.status_code for r in results]==list(expected),[r.text for r in results]
    return results


@pytest.mark.asyncio
async def test_same_task_parallel_lock_accumulates_once(payroll_transactions, monkeypatch):
    s=payroll_transactions; before=await read_state(s)
    results=await lock_pair(s,monkeypatch,s.tids[0],s.tids[0])
    assert sum(r.json()['idempotent'] for r in results)==1
    after=await read_state(s); d=before['details'][0]
    assert D(after['ledger']['income'])==D(d['gross']) and D(after['ledger']['tax'])==D(d['tax'])
    assert D(after['ledger']['deduction'])==D(d['si'])+D(d['hf'])
    assert after['ledger']['version']==1 and after['details'][0]['status']=='locked'
    original = after['tasks'][0]
    actor = (await s.a.get('/api/v1/auth/me')).json()
    assert original['lock_actor'] == actor['user_id'] and original['lock_login'] == actor['username']
    repeated = await s.b.post(f"/api/v1/payroll/tasks/{s.tids[0]}/lock", json={})
    assert repeated.json()['idempotent'] and (await read_state(s))['tasks'][0] == original
    listed = (await s.b.get('/api/v1/payroll/tasks', params={'period':'2026-11'})).json()
    row = next(item for item in listed if item['id'] == s.tids[0])
    assert row['whole_locked_task_visible'] and row['locked_by_login'] == original['lock_login']
    assert 'locked_by_user_id' not in row
    assert after['tasks'][0]['status']=='locked' and after['tasks'][1]==before['tasks'][1]
    assert {k:v for k,v in after['details'][0].items() if k!='status'}=={k:v for k,v in d.items() if k!='status'}
    assert after['details'][1]==before['details'][1]
    print(json.dumps(dict(proof='SAME_TASK_SINGLE_ACCUMULATION', result=after),ensure_ascii=False))


@pytest.mark.asyncio
@pytest.mark.parametrize('existing',[False,True])
async def test_different_tasks_same_employee_ledger_no_lost_update(payroll_transactions,monkeypatch,existing):
    s=payroll_transactions
    if existing:
        async with s.factory() as db:
            db.add(TaxLedger(employee_id=s.eid,tax_year=2026,cumulative_income=D('15000'),cumulative_tax_paid=D('300'),cumulative_special_deduction=D('1000'),months_paid=11,cumulative_tax_free=D('0'),tax_basis={'version':1,'period':'2026-11'}));await db.commit()
        for idx in [0,1]:assert (await s.retrial(idx)).status_code==200
    before=await read_state(s)
    results=await lock_pair(s,monkeypatch,*s.tids,expected=(200,409))
    assert results[1].json()['code']=='PAYROLL_TAX_CHANGED'
    assert (await s.retrial(1)).status_code==200
    retry=await s.b.post(f'/api/v1/payroll/tasks/{s.tids[1]}/lock',json={});assert retry.status_code==200
    after=await read_state(s)
    assert D(after['ledger']['income'])==sum(D(d['gross']) for d in before['details'])+(D('15000') if existing else 0)
    assert D(after['ledger']['tax'])==sum(D(d['tax']) for d in after['details'])+(D('300') if existing else 0)
    assert D(after['ledger']['deduction'])==sum(D(d['si'])+D(d['hf']) for d in before['details'])+(D('1000') if existing else 0)
    assert after['ledger']['version']==(3 if existing else 2) and after['ledger']['months']==11
    assert all(d['status']=='locked' for d in after['details'])
    assert after['details'][0]['gross']==before['details'][0]['gross'] and after['details'][1]['gross']==before['details'][1]['gross']
    print(json.dumps(dict(proof='DISTINCT_TASKS_NO_LOST_UPDATE',existing=existing,result=after),ensure_ascii=False))


@pytest.mark.asyncio
@pytest.mark.parametrize('existing',[False,True])
@pytest.mark.parametrize('stage',['tax','all'])
async def test_failure_after_tax_write_rolls_back_entire_lock_then_retry(payroll_transactions,monkeypatch,existing,stage):
    import app.api.payroll as service
    s=payroll_transactions
    if existing:
        async with s.factory() as db:
            db.add(TaxLedger(employee_id=s.eid,tax_year=2026,cumulative_income=D('15000'),cumulative_tax_paid=D('300'),months_paid=11,cumulative_tax_free=D('0'),tax_basis={'version':1,'period':'2026-11'}));await db.commit()
        assert (await s.retrial(0)).status_code==200
    before=await read_state(s); original=service._accumulate_tax_ledger
    async def broken(db,task,details):
        await original(db,task,details);await db.flush()
        async def fail():
            await db.flush()
            raise IntegrityError('isolated failure after payroll lock writes',{},Exception('isolated'))
        if stage=='tax':await fail()
        else:db.commit=fail
    with monkeypatch.context() as m:
        m.setattr(service,'_accumulate_tax_ledger',broken)
        with pytest.raises(IntegrityError):await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})
    assert await read_state(s)==before
    r=await s.b.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={});assert r.status_code==200 and not r.json()['idempotent']
    after=await read_state(s)
    assert D(after['ledger']['income'])==D(before['details'][0]['gross'])+(D('15000') if existing else 0)
    assert after['ledger']['version']==(2 if existing else 1)
    print(json.dumps(dict(proof='FAILED_LOCK_FULL_ROLLBACK_RETRY',existing=existing,stage=stage,result=after),ensure_ascii=False))
