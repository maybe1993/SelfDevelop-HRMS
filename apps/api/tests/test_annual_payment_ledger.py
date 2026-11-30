"""内部登记事务的真实数据库检查；不替代工资接口集成或实际年度发薪。"""
import asyncio
from decimal import Decimal as D
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from app.models.annual_payment import AnnualPayrollRecord
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.system import Employee
from app.services.annual_payment_ledger import basis, record, history
from app.services.annual_payment_projection import AnnualPaymentError
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions


@pytest_asyncio.fixture
async def ledger_state(payroll_transactions):
    s=payroll_transactions
    try:yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))
            # 新增月份仍归夹具原方案，父夹具按方案清理全部明细和任务。
            await db.commit()


def proof(s,period='2026-11',**kwargs):
    args=dict(concentrated_amount=D('100'),available_pay=D('100'),incurred=D(0),prior_carry=D(0),previous=[],sources={'test_only':'transaction_mechanism'})
    args.update(kwargs)
    return basis(s.eid,period,**args)


async def detail(db,s,index=0):
    return await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==s.tids[index]))


async def locked_record(db,s,p,index=0):
    d=await detail(db,s,index);d.status='locked';d.annual_payroll_basis=p
    task=await db.get(PayrollTask,d.task_id);task.status='locked'
    return await record(db,d,p,s.aid)


@pytest.mark.asyncio
async def test_trial_cannot_register_and_failed_transaction_leaves_no_use(ledger_state):
    s=ledger_state;p=proof(s)
    async with s.factory() as db:
        d=await detail(db,s);d.annual_payroll_basis=p
        with pytest.raises(AnnualPaymentError):await record(db,d,p,s.aid)
        await db.rollback()
        await locked_record(db,s,p)
        await db.rollback()
    async with s.factory() as db:
        assert (await history(db,s.eid,2026))['rows']==[]
        assert (await detail(db,s)).status=='draft'


@pytest.mark.asyncio
async def test_detail_locked_but_task_not_locked_cannot_register(ledger_state):
    s=ledger_state;p=proof(s)
    async with s.factory() as db:
        d=await detail(db,s);d.status='locked';d.annual_payroll_basis=p
        assert (await db.get(PayrollTask,d.task_id)).status=='calculated'
        with pytest.raises(AnnualPaymentError):await record(db,d,p,s.aid)
        await db.rollback()
        assert (await history(db,s.eid,2026))['rows']==[]


@pytest.mark.asyncio
async def test_repeat_same_locked_detail_does_not_register_twice(ledger_state):
    s=ledger_state;p=proof(s)
    async with s.factory() as db:
        first=await locked_record(db,s,p);first_id=first.id;await db.commit()
    async with s.factory() as db:
        d=await detail(db,s);again=await record(db,d,p,s.aid);assert again.id==first_id
        await db.commit();state=await history(db,s.eid,2026)
        assert len(state['rows'])==1 and state['paid']==100 and state['carry']==0


@pytest.mark.asyncio
async def test_second_task_same_employee_and_month_rejected(ledger_state):
    s=ledger_state;p=proof(s)
    async with s.factory() as db:
        await locked_record(db,s,p);await db.commit()
    async with s.factory() as db:
        with pytest.raises(AnnualPaymentError):await locked_record(db,s,p,1)
        await db.rollback()
        assert (await detail(db,s,1)).status=='draft'
        assert len((await history(db,s.eid,2026))['rows'])==1


@pytest.mark.asyncio
async def test_carry_continues_across_months_and_changed_record_is_rejected(ledger_state):
    s=ledger_state;p=proof(s,concentrated_amount=D(0),available_pay=D(0),incurred=D('450'))
    async with s.factory() as db:
        await locked_record(db,s,p);await db.commit()
        state=await history(db,s.eid,2026)
        assert state['carry']==450
        task=PayrollTask(period='2026-12',scheme_id=s.schemes[0],status='locked',rule_version='v1',idempotency_key=uuid4().hex)
        db.add(task);await db.flush()
        p2=proof(s,'2026-12',concentrated_amount=D('1000'),available_pay=D('1000'),incurred=D('50'),prior_carry=state['carry'],previous=state['previous'])
        d=PayrollDetail(task_id=task.id,employee_id=s.eid,period='2026-12',status='locked',annual_payroll_basis=p2)
        db.add(d);await db.flush();row=await record(db,d,p2,s.aid);rid=row.id;await db.commit()
        state=await history(db,s.eid,2026)
        assert state['carry']==0 and state['paid']==1000 and len(state['rows'])==2
        assert row.applied_deductions==500
        row=await db.get(AnnualPayrollRecord,rid);row.carry_balance=D(1);await db.commit()
        with pytest.raises(AnnualPaymentError):await history(db,s.eid,2026)


@pytest.mark.asyncio
async def test_carry_crosses_year_but_paid_amounts_stay_in_each_year(ledger_state):
    s=ledger_state
    async with s.factory() as db:
        p=proof(s,concentrated_amount=D('100'),available_pay=D(0),incurred=D('450'))
        await locked_record(db,s,p);await db.commit()
        state=await history(db,s.eid,2027)
        assert state['carry']==450 and state['paid']==0 and len(state['rows'])==1
        task=PayrollTask(period='2027-01',scheme_id=s.schemes[0],status='locked',rule_version='v1',idempotency_key=uuid4().hex)
        db.add(task);await db.flush()
        p2=proof(s,'2027-01',concentrated_amount=D('1000'),available_pay=D('1000'),incurred=D(0),prior_carry=state['carry'],previous=state['previous'])
        d=PayrollDetail(task_id=task.id,employee_id=s.eid,period='2027-01',status='locked',annual_payroll_basis=p2)
        db.add(d);await db.flush();await record(db,d,p2,s.aid);await db.commit()
        assert (await history(db,s.eid,2027))['paid']==1000
        assert (await history(db,s.eid,2026))['paid']==100
        assert (await history(db,s.eid,2027))['carry']==0


@pytest.mark.asyncio
async def test_two_transactions_really_wait_then_only_one_records(ledger_state):
    s=ledger_state;p=proof(s)
    blocker=s.factory();await blocker.begin()
    await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    async def attempt(index):
        async with s.factory() as db:
            try:
                await locked_record(db,s,p,index);await db.commit();return 'RECORDED'
            except AnnualPaymentError:
                await db.rollback();return 'REJECTED'
    tasks=[asyncio.create_task(attempt(i)) for i in [0,1]]
    try:
        async def wait_both():
            for _ in range(200):
                async with s.factory() as db:
                    count=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR UPDATE%'"))
                if count>=2:return
                await asyncio.sleep(.025)
            raise AssertionError('两笔年度登记没有真实进入等待')
        await asyncio.wait_for(wait_both(),10)
        assert not any(t.done() for t in tasks)
    finally:
        await blocker.rollback();await blocker.close();results=await asyncio.gather(*tasks,return_exceptions=True)
    assert sorted(results)==['RECORDED','REJECTED']
    async with s.factory() as db:assert len((await history(db,s.eid,2026))['rows'])==1
