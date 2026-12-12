"""隔离真实HTTP核定、归还与后续工资，不使用正式业务资料。"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal as D
import pytest
import pytest_asyncio
from sqlalchemy import select,delete,text
from app.models.annual_payment import AnnualBalanceEvent,AnnualPayrollRecord
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api,trial,lock,december,get_detail
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role
from tests.test_annual_recoveries_api import original_wages
from tests.test_salary_profile_waiting_access import (
    read_after_payroll_read_revocation, revoke_payroll_read_while_waiting,
)


@pytest_asyncio.fixture
async def balances(annual_api):
    s=annual_api
    try:
        assert (await trial(s)).status_code==200
        assert (await lock(s,s.tids[0])).status_code==200
        async with s.factory() as db:
            e=await db.get(Employee,s.eid);e.status='left';e.leave_date=datetime(2026,11,30,tzinfo=timezone.utc)
            await db.commit()
        s.balance_path=f'/api/v1/payroll/annual-balances/{s.eid}'
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id==s.eid));await db.commit()


async def body(s,action='recover',amount=None,key='first',reference='',category='social_insurance'):
    r=await s.a.get(s.balance_path);assert r.status_code==200,r.status_code
    value=r.json();source=next(r for r in value['state']['sources'] if r['category']==category)
    balance=next(r for r in value['state']['balances'] if r['source_id']==source['source_id'])
    return dict(expected_configuration_token=value['configuration_token'],request_key=key,
        source_id=source['source_id'],action=action,
        amount=amount if amount is not None else balance['remaining'],
        reason='合成离职余款核对',reference=reference,effective_period='2026-12')


async def recover_housing(s):
    b=await body(s,key='housing',category='housing_fund')
    assert (await s.a.post(s.balance_path,json=b)).status_code==201


async def social_balance(s):
    value=(await s.a.get(s.balance_path)).json()['state']
    source=next(r for r in value['sources'] if r['category']=='social_insurance')
    return next(r for r in value['balances'] if r['source_id']==source['source_id'])


@pytest.mark.asyncio
async def test_review_does_not_collect_waiver_receipt_then_payroll_once(balances):
    s=balances
    async with s.factory() as db:
        original=(await db.scalar(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))).basis
    b=await body(s);r=await s.a.post(s.balance_path,json=b);assert r.status_code==201
    assert (await s.a.post(s.balance_path,json=b)).json()['idempotent']
    assert (await social_balance(s))['remaining']=='500.00'
    await recover_housing(s)
    w=await body(s,'waive','100','waiver');assert (await s.a.post(s.balance_path,json=w)).status_code==201
    cash=await body(s,'receipt','200','cash','合成实际归还凭据001');assert (await s.a.post(s.balance_path,json=cash)).status_code==201
    assert (await social_balance(s))['remaining']=='200.00'
    # 另一个请求编号不能再次采用同一实际归还凭据。
    duplicate=await body(s,'receipt','10','duplicate','合成实际归还凭据001')
    assert (await s.a.post(s.balance_path,json=duplicate)).status_code==409
    async with s.factory() as db:
        assert (await db.scalar(select(AnnualPayrollRecord).where(AnnualPayrollRecord.employee_id==s.eid))).basis==original
        # 隔离模拟后续重新任职；核定记录仍保留，检验下一笔工资只收剩余款。
        e=await db.get(Employee,s.eid);e.status='active';e.leave_date=None;await db.commit()
    await december(s);r=await trial(s,period='2026-12');assert r.status_code==200,r.status_code
    d=await get_detail(s,r.json()['task_id']);a=d.annual_payroll_basis['sources']['allocation']
    assert D(a['applied_total'])==900 and D(a['carry_total'])==0
    assert len(d.annual_payroll_basis['sources']['context']['review_events'])==4
    assert (await lock(s,r.json()['task_id'])).status_code==200
    completed=(await s.a.get(s.balance_path)).json()['state']['balances']
    assert completed and all(r['remaining']=='0.00' for r in completed)
    assert sum(D(r['payroll_collected']) for r in completed)==300
    assert sum(D(r['received']) for r in completed)==200
    assert sum(D(r['waived']) for r in completed)==100


@pytest.mark.asyncio
async def test_stale_balance_and_trial_rejected_after_receipt(balances):
    s=balances;old=await body(s,'waive','100','old')
    assert (await s.a.post(s.balance_path,json=await body(s))).status_code==201
    await recover_housing(s)
    assert (await s.a.post(s.balance_path,json=old)).status_code==409
    # 已形成试算后再保存归还记录，锁定必须重新试算，不能采用旧扣回额。
    async with s.factory() as db:
        e=await db.get(Employee,s.eid);e.status='active';e.leave_date=None;await db.commit()
    await december(s);r=await trial(s,period='2026-12');assert r.status_code==200
    async with s.factory() as db:
        e=await db.get(Employee,s.eid);e.status='left';e.leave_date=datetime(2026,11,30,tzinfo=timezone.utc);await db.commit()
    assert (await s.a.post(s.balance_path,json=await body(s,'receipt','100','cash','合成归还002'))).status_code==201
    async with s.factory() as db:
        e=await db.get(Employee,s.eid);e.status='active';e.leave_date=None;await db.commit()
    assert (await lock(s,r.json()['task_id'])).status_code==409


@pytest.mark.asyncio
async def test_hidden_readonly_scope_and_locked_month_protect_balances(balances):
    s=balances;b=await body(s)
    reader=await role_login(s,['payroll:read'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await reader.get(s.balance_path)).status_code==200
    assert (await reader.post(s.balance_path,json=b)).status_code==403
    hidden=await role_login(s,['payroll:read','payroll:adjust'],{})
    value=(await hidden.get(s.balance_path)).json();assert value['state'] is None and value['events']==[] and not value['can_review']
    assert (await hidden.post(s.balance_path,json=b)).status_code==403
    assert (await patch_role(s.a,s.rid,dict(data_scope_type='self'))).status_code==200
    limited=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await limited.get(s.balance_path)).status_code==404
    assert (await limited.post(s.balance_path,json=b)).status_code==404
    assert (await s.a.post(s.balance_path,json=b|{'effective_period':'2026-11'})).status_code==409
    assert (await s.a.post(s.balance_path,json=b|{'action':'payroll_repayment'})).status_code==422


@pytest.mark.asyncio
async def test_two_different_operators_waiting_old_balance_only_one_saves(balances):
    s=balances;b=await body(s,'waive','100','admin')
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    requests=[asyncio.create_task(s.a.post(s.balance_path,json=b)),asyncio.create_task(worker.post(s.balance_path,json=b|{'request_key':'other-operator'}))]
    try:
        for _ in range(400):
            async with s.factory() as db:
                n=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
            if n>=2:break
            await asyncio.sleep(.025)
        else:raise AssertionError('两位经办没有同时真实等待')
        assert all(not r.done() for r in requests)
    finally:
        await blocker.rollback();await blocker.close();results=await asyncio.gather(*requests)
    assert sorted(r.status_code for r in results)==[201,409]
    assert (await social_balance(s))['remaining']=='400.00'


@pytest.mark.asyncio
async def test_corrupt_saved_review_pauses_read_and_trial(balances):
    s=balances;assert (await s.a.post(s.balance_path,json=await body(s))).status_code==201
    async with s.factory() as db:
        e=await db.scalar(select(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id==s.eid));e.event=None
        employee=await db.get(Employee,s.eid);employee.status='active';employee.leave_date=None;await db.commit()
    assert (await s.a.get(s.balance_path)).status_code==409
    await december(s);r=await trial(s,period='2026-12');assert r.status_code==409


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'permission', 'display', 'scope', 'payroll_read'])
async def test_waiting_review_checks_permission_and_money_after_employee_lock(balances,change):
    s=balances;b=await body(s)
    if change == 'payroll_read':
        baseline = await s.a.get(s.balance_path)
        assert baseline.status_code == 200
        protected = await original_wages(s)
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    pending=asyncio.create_task(worker.post(s.balance_path,json=b))
    try:
        for _ in range(400):
            async with s.factory() as db:
                n=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
            if n:break
            await asyncio.sleep(.025)
        else:raise AssertionError('核定保存未真正等待员工锁')
        if change == 'payroll_read':
            await revoke_payroll_read_while_waiting(s, blocker, pending, 'payroll:adjust')
        elif change!='none':
            changes={'permission':{'permission_codes':['payroll:read']},'display':{'field_visibility':{},
                'expected_field_visibility':{'payroll:view_amount':{'payroll':'visible'}}},'scope':{'data_scope_type':'self'}}[change]
            assert (await patch_role(s.a,s.rid,changes)).status_code==200
    finally:
        await blocker.rollback();await blocker.close();r=await asyncio.wait_for(pending,10)
    assert r.status_code==(201 if change=='none' else 401)
    async with s.factory() as db:
        assert len(list((await db.scalars(select(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id==s.eid))).all()))==(1 if change=='none' else 0)
    if change == 'payroll_read':
        reader = await read_after_payroll_read_revocation(s, worker, 'payroll:adjust')
        after = await reader.get(s.balance_path)
        assert after.status_code == 200 and after.json() == baseline.json()
        assert await original_wages(s) == protected


@pytest.mark.asyncio
async def test_shanghai_december_leave_cannot_review_against_november_lock(balances):
    s=balances
    async with s.factory() as db:
        employee=await db.get(Employee,s.eid)
        employee.leave_date=datetime(2026,11,30,16,tzinfo=timezone.utc);await db.commit()
    r=await s.a.get(s.balance_path);assert r.status_code==200
    assert r.json()['can_review'] is False
    assert (await s.a.post(s.balance_path,json=await body(s))).status_code==409
