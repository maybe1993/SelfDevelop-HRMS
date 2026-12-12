"""真实登录及隔离数据库检查年度多发款核定；不使用正式资料。"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal as D
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from app.models.annual_payment import AnnualBalanceEvent, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryRegistration, AnnualRecoveryEvent
from app.models.payroll import PayrollDetail, TaxLedger
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api, plan, trial, lock
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role
from tests.test_salary_profile_waiting_access import (
    read_after_payroll_read_revocation, revoke_payroll_read_while_waiting,
)


async def salary(s, amount):
    path=f'/api/v1/hr/employees/{s.eid}/salary-profiles'
    previous=await s.a.get(path);assert previous.status_code==200
    r=await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json=dict(
        expected_configuration_token=previous.json()['configuration_token'], effective_from='2026-01-01',
        monthly_salary=None,annual_salary=amount,annual_payout_mode='quarterly',monthly_payout_ratio='0'))
    assert r.status_code==200,r.status_code


async def original_wages(s):
    async with s.factory() as db:
        values={}
        for cls in [PayrollDetail,AnnualPayrollRecord,TaxLedger]:
            rows=(await db.scalars(select(cls).where(cls.employee_id==s.eid).order_by(cls.id if hasattr(cls,'id') else cls.employee_id))).all()
            values[cls.__tablename__]=[{c.name:str(getattr(r,c.name)) for c in cls.__table__.columns} for r in rows]
        return values


@pytest_asyncio.fixture
async def overpaid(annual_api):
    s=annual_api
    try:
        await salary(s,'1200');await plan(s,[dict(month=11,ratio='1')])
        r=await trial(s);assert r.status_code==200,r.status_code
        assert (await lock(s,r.json()['task_id'])).status_code==200
        async with s.factory() as db:
            employee=await db.get(Employee,s.eid);employee.status='left'
            employee.leave_date=datetime(2026,11,30,tzinfo=timezone.utc);await db.commit()
        await salary(s,'600')
        s.recovery_path=f'/api/v1/payroll/annual-recoveries/{s.eid}'
        s.original_recovery_wages=await original_wages(s)
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==s.eid))
            await db.execute(delete(AnnualRecoveryRegistration).where(AnnualRecoveryRegistration.employee_id==s.eid))
            await db.execute(delete(AnnualBalanceEvent).where(AnnualBalanceEvent.employee_id==s.eid));await db.commit()


async def state(s, client=None):
    r=await (client or s.a).get(s.recovery_path,params={'year':2026})
    assert r.status_code==200,r.status_code
    return r.json()


async def registration(s,key='claim',amount='70.00'):
    value=await state(s);assert len(value['candidates'])==1
    row=value['candidates'][0]
    assert row['original_period']=='2026-11' and row['annual_paid']=='200.00' and row['annual_entitlement']=='50.00'
    assert row['source_overpayment']=='150.00'
    return dict(expected_configuration_token=value['configuration_token'],request_key=key,source_id=row['source_id'],
        receivable_amount=amount,effective_period='2026-12',reason='合成年度多发核定',verification_basis='税款、个人缴费分别核对后，实际需收回此金额')


async def create(s,key='claim'):
    b=await registration(s,key);r=await s.a.post(s.recovery_path,params={'year':2026},json=b)
    assert r.status_code==201,r.status_code
    return r.json()['id'],b


async def receipt(s,key='cash',amount='20.00',reference='合成实际归还001',action='receipt'):
    value=await state(s)
    return dict(expected_configuration_token=value['configuration_token'],request_key=key,action=action,
        amount=amount,effective_period='2026-12',reason='合成收回核对',reference=reference)


def event_path(s,rid):return f'{s.recovery_path}/{rid}/events'


@pytest.mark.asyncio
async def test_register_actual_receivable_receive_partial_and_keep_original_wages(overpaid):
    s=overpaid;rid,b=await create(s)
    assert (await s.a.post(s.recovery_path,params={'year':2026},json=b)).json()['idempotent']
    initial=(await state(s))['books'][0]['state']
    assert initial['registration']['gross_overpayment']=='150.00' and initial['balance']['remaining']=='70.00'
    cash=await receipt(s);r=await s.a.post(event_path(s,rid),json=cash);assert r.status_code==201
    assert (await s.a.post(event_path(s,rid),json=cash)).json()['idempotent']
    after=(await state(s))['books'][0]['state']
    assert after['balance']==dict(remaining='50.00',received='20.00',payroll_collected='0.00',cancelled='0.00')
    assert len(after['events'])==1
    assert await original_wages(s)==s.original_recovery_wages
    assert (await s.a.post(event_path(s,rid),json=cash|{'amount':'21'})).status_code==409
    duplicate=await receipt(s,'different','1')
    assert (await s.a.post(event_path(s,rid),json=duplicate)).status_code==409


@pytest.mark.asyncio
async def test_stale_registration_duplicate_source_and_stale_cash_cannot_save(overpaid):
    s=overpaid;old=await registration(s,'old');rid,_=await create(s)
    assert (await s.a.post(s.recovery_path,params={'year':2026},json=old)).status_code==409
    fresh=await registration(s,'another')
    assert (await s.a.post(s.recovery_path,params={'year':2026},json=fresh)).status_code==409
    first=await receipt(s);other=await receipt(s,'other',reference='另一凭据')
    assert (await s.a.post(event_path(s,rid),json=first)).status_code==201
    assert (await s.a.post(event_path(s,rid),json=other)).status_code==409


@pytest.mark.asyncio
async def test_unused_cancel_is_kept_and_can_re_register_but_received_cannot_cancel(overpaid):
    s=overpaid;rid,_=await create(s)
    void=await receipt(s,'void','0','',action='cancel')
    assert (await s.a.post(event_path(s,rid),json=void)).status_code==201
    rid2,_=await create(s,'replacement')
    assert rid2!=rid and len((await state(s))['books'])==2
    assert (await s.a.post(event_path(s,rid2),json=await receipt(s))).status_code==201
    assert (await s.a.post(event_path(s,rid2),json=await receipt(s,'void2','0','',action='cancel'))).status_code==409
    assert await original_wages(s)==s.original_recovery_wages


@pytest.mark.asyncio
async def test_readonly_hidden_no_function_and_self_scope_use_configured_roles(overpaid):
    s=overpaid;rid,b=await create(s);cash=await receipt(s)
    reader=await role_login(s,['payroll:read'],{'payroll:view_amount':{'payroll':'visible'}})
    assert len((await state(s,reader))['books'])==1
    assert (await reader.post(s.recovery_path,params={'year':2026},json=b)).status_code==403
    assert (await reader.post(event_path(s,rid),json=cash)).status_code==403
    hidden=await role_login(s,['payroll:read','payroll:adjust'],{})
    value=await state(s,hidden)
    assert value['amounts_hidden'] and not value['can_manage'] and value['books']==value['candidates']==[]
    assert '150.00' not in str(value) and '70.00' not in str(value)
    assert (await hidden.post(event_path(s,rid),json=cash)).status_code==403
    no_function=await role_login(s,['employee:read'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await no_function.get(s.recovery_path,params={'year':2026})).status_code==403
    assert (await patch_role(s.a,s.rid,dict(data_scope_type='self'))).status_code==200
    limited=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await limited.get(s.recovery_path,params={'year':2026})).status_code==404
    assert (await limited.post(s.recovery_path,params={'year':2026},json=b)).status_code==404
    assert (await limited.post(event_path(s,rid),json=cash)).status_code==404


@pytest.mark.asyncio
async def test_locked_period_unknown_source_overpayment_and_fake_payroll_are_rejected(overpaid):
    s=overpaid;b=await registration(s)
    for changed in [b|{'effective_period':'2026-11'},b|{'source_id':'unknown'},b|{'receivable_amount':'151'},b|{'verification_basis':'***'}]:
        assert (await s.a.post(s.recovery_path,params={'year':2026},json=changed)).status_code==409
    rid,_=await create(s);cash=await receipt(s)
    assert (await s.a.post(event_path(s,rid),json=cash|{'effective_period':'2026-11'})).status_code==409
    assert (await s.a.post(event_path(s,rid),json=cash|{'action':'payroll_repayment'})).status_code==422
    assert (await s.a.post(event_path(s,rid+999999),json=cash)).status_code==404
    assert await original_wages(s)==s.original_recovery_wages


@pytest.mark.asyncio
async def test_changed_original_basis_pauses_cash_but_allows_unused_void(overpaid):
    s=overpaid;rid,_=await create(s)
    await salary(s,'700')
    assert (await state(s))['books'][0]['source_changed']
    assert (await s.a.post(event_path(s,rid),json=await receipt(s))).status_code==409
    assert (await s.a.post(event_path(s,rid),json=await receipt(s,'void','0','',action='cancel'))).status_code==201


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['registration','event'])
async def test_corrupt_saved_history_pauses_read_and_write(overpaid,damage):
    s=overpaid;rid,b=await create(s)
    if damage=='event':assert (await s.a.post(event_path(s,rid),json=await receipt(s))).status_code==201
    async with s.factory() as db:
        if damage=='registration':
            row=await db.get(AnnualRecoveryRegistration,rid);row.registration=None
        else:
            row=await db.scalar(select(AnnualRecoveryEvent).where(AnnualRecoveryEvent.registration_id==rid));row.event=None
        await db.commit()
    assert (await s.a.get(s.recovery_path,params={'year':2026})).status_code==409
    assert (await s.a.post(s.recovery_path,params={'year':2026},json=b|{'request_key':'another'})).status_code==409


async def wait_for_lock(s,count):
    for _ in range(400):
        async with s.factory() as db:
            n=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
        if n>=count:return
        await asyncio.sleep(.025)
    raise AssertionError('保存请求没有真实等待员工事务锁')


@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['registration','receipt'])
async def test_two_different_operators_waiting_only_one_saves(overpaid,operation):
    s=overpaid
    if operation=='registration':
        path=s.recovery_path+'?year=2026';body=await registration(s);other=body|{'request_key':'other'}
    else:
        rid,_=await create(s);path=event_path(s,rid);body=await receipt(s);other=body|{'request_key':'other','reference':'另一收款凭据'}
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    requests=[asyncio.create_task(s.a.post(path,json=body)),asyncio.create_task(worker.post(path,json=other))]
    try:
        await wait_for_lock(s,2);assert all(not r.done() for r in requests)
    finally:
        await blocker.rollback();await blocker.close();results=await asyncio.wait_for(asyncio.gather(*requests),20)
    assert sorted(r.status_code for r in results)==[201,409]
    # 两个登录先后顺序不固定，核对最终留下的凭据和金额。
    winner = next(i for i, response in enumerate(results) if response.status_code == 201)
    accepted = results[winner].json()
    submitted = (body, other)[winner]
    actor = (s.aid, s.uid)[winner]
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] not in {
        s.a.cookies['session_id'], worker.cookies['session_id']}
    [book] = (await state(s, reader))['books']
    after = book['state']
    paid = operation == 'receipt'
    assert after['balance'] == dict(remaining='50.00' if paid else '70.00',
                                    received='20.00' if paid else '0.00',
                                    payroll_collected='0.00', cancelled='0.00')
    assert len(after['events']) == int(paid)
    async with s.factory() as db:
        [record] = (await db.scalars(select(AnnualRecoveryRegistration).where(
            AnnualRecoveryRegistration.employee_id == s.eid))).all()
        events = (await db.scalars(select(AnnualRecoveryEvent).where(
            AnnualRecoveryEvent.employee_id == s.eid))).all()
        if paid:
            [saved] = events
            assert saved.registration_id == record.id == rid
            assert saved.event['reference'] == submitted['reference']
            assert D(saved.event['amount']) == 20
        else:
            assert not events
            saved = record
        assert (saved.id, saved.created_by, saved.request_key) == (accepted['id'], actor, submitted['request_key'])
    assert await original_wages(s) == s.original_recovery_wages


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'permission', 'display', 'scope', 'payroll_read'])
@pytest.mark.parametrize('operation',['registration','receipt'])
async def test_waiting_save_rechecks_current_role_login(overpaid,change,operation):
    s=overpaid
    if operation=='registration':path=s.recovery_path+'?year=2026';body=await registration(s)
    else:rid,_=await create(s);path=event_path(s,rid);body=await receipt(s)
    if change == 'payroll_read':
        before = await state(s)
        protected = await original_wages(s)
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    pending=asyncio.create_task(worker.post(path,json=body))
    try:
        await wait_for_lock(s,1)
        if change == 'payroll_read':
            await revoke_payroll_read_while_waiting(s, blocker, pending, 'payroll:adjust')
        elif change!='none':
            changes={'permission':dict(permission_codes=['payroll:read']),
                'display':dict(field_visibility={},expected_field_visibility={'payroll:view_amount':{'payroll':'visible'}}),
                'scope':dict(data_scope_type='self')}[change]
            assert (await patch_role(s.a,s.rid,changes)).status_code==200
    finally:
        await blocker.rollback();await blocker.close();result=await asyncio.wait_for(pending,20)
    assert result.status_code==(201 if change=='none' else 401)
    async with s.factory() as db:
        cls=AnnualRecoveryRegistration if operation=='registration' else AnnualRecoveryEvent
        rows=(await db.scalars(select(cls).where(cls.employee_id==s.eid))).all()
        assert len(rows)==(1 if change=='none' else 0)
    if change == 'payroll_read':
        reader = await read_after_payroll_read_revocation(s, worker, 'payroll:adjust')
        assert await state(s, reader) == before
        assert await original_wages(s) == protected


@pytest.mark.asyncio
@pytest.mark.parametrize('first',['annual','old_balance'])
async def test_actual_receipt_not_reused_between_original_debt_and_annual_recovery(overpaid,first):
    s=overpaid;rid,_=await create(s)
    old_path=f'/api/v1/payroll/annual-balances/{s.eid}'
    async def old_body(action,key):
        value=(await s.a.get(old_path)).json();source=next(r for r in value['state']['sources'] if r['category']=='social_insurance')
        return dict(expected_configuration_token=value['configuration_token'],request_key=key,source_id=source['source_id'],
            action=action,amount='10.00',reason='合成原垫付款核对',reference='合成共用凭据' if action=='receipt' else '',effective_period='2026-12')
    # 原待扣款先核定收回，再分别尝试同一收款凭据的两个入口。
    assert (await s.a.post(old_path,json=await old_body('recover','recover-old'))).status_code==201
    if first=='annual':
        assert (await s.a.post(event_path(s,rid),json=await receipt(s,reference='合成共用凭据'))).status_code==201
        assert (await s.a.post(old_path,json=await old_body('receipt','cash-old'))).status_code==409
    else:
        assert (await s.a.post(old_path,json=await old_body('receipt','cash-old'))).status_code==201
        assert (await s.a.post(event_path(s,rid),json=await receipt(s,reference='合成共用凭据'))).status_code==409
    assert await original_wages(s)==s.original_recovery_wages
