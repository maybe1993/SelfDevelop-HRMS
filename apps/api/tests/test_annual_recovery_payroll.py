"""真实HTTP工资试算、锁定与年度待收款，全部在服务器隔离库执行。"""
import asyncio
from datetime import date,timedelta
from decimal import Decimal as D
import pytest
import pytest_asyncio
from sqlalchemy import select,delete,text
from app.models.annual_recovery import AnnualRecoveryRegistration,AnnualRecoveryEvent
from app.models.annual_payment import AnnualPayrollRecord
from app.models.payroll import SalaryItem,PayrollDetail,TaxLedger
from app.models.attendance import ShiftSchedule,PunchRecord
from app.models.hr import SalaryProfile
from app.models.payroll_tax_config import PayrollTaxInput
from app.services.annual_payment_ledger import history
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api,plan,trial,lock,december,get_detail
from tests.test_annual_recoveries_api import salary,wait_for_lock
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role,patch_user


async def debt(s):
    r=await s.a.get(s.recovery_path,params={'year':2026});assert r.status_code==200,r.status_code
    return r.json()


async def register(s,key='claim',amount='70.00'):
    value=await debt(s);assert len(value['candidates'])==1
    c=value['candidates'][0];assert c['annual_paid']=='200.00' and c['annual_entitlement']=='100.00'
    r=await s.a.post(s.recovery_path,params={'year':2026},json=dict(expected_configuration_token=value['configuration_token'],
        request_key=key,source_id=c['source_id'],receivable_amount=amount,effective_period='2026-12',reason='合成多发款核对',verification_basis='税款、个人缴费分别核对后确认实际需收回金额'))
    assert r.status_code==201,r.status_code
    s.recovery_id=r.json()['id'];return r.json()


async def receipt(s,amount='10',key='cash',period='2026-12'):
    value=await debt(s)
    return await s.a.post(f'{s.recovery_path}/{s.recovery_id}/events',json=dict(expected_configuration_token=value['configuration_token'],
        request_key=key,action='receipt',amount=amount,effective_period=period,reason='合成实际归还',reference='已核对凭据:'+key))


async def original_november(s):
    async with s.factory() as db:
        result={}
        for cls in [PayrollDetail,AnnualPayrollRecord]:
            rows=(await db.scalars(select(cls).where(cls.employee_id==s.eid,cls.period=='2026-11').order_by(cls.id))).all()
            result[cls.__tablename__]=[{c.name:str(getattr(r,c.name)) for c in cls.__table__.columns} for r in rows]
        return result


@pytest_asyncio.fixture
async def recoverable(annual_api):
    s=annual_api
    try:
        await salary(s,'1200');await plan(s,[dict(month=11,ratio='1')])
        r=await trial(s);assert r.status_code==200
        assert (await lock(s,r.json()['task_id'])).status_code==200
        await salary(s,'600');await plan(s,[dict(month=11,ratio='1')])
        s.recovery_path=f'/api/v1/payroll/annual-recoveries/{s.eid}'
        await register(s)
        async with s.factory() as db:
            for sid in s.schemes:
                db.add_all([SalaryItem(scheme_id=sid,code='EXTRA',name='合成当期收入',formula='450',item_type='income',calc_order=5),
                    SalaryItem(scheme_id=sid,code='RECOVERY',name='年度多发款本期扣回',formula='annual_overpayment_repayment',item_type='deduction',calc_order=30)])
            await db.commit()
        await december(s);s.original_november=await original_november(s)
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==s.eid))
            await db.execute(delete(AnnualRecoveryRegistration).where(AnnualRecoveryRegistration.employee_id==s.eid));await db.commit()


@pytest.mark.asyncio
async def test_partial_lock_collects_once_preserves_old_wage_and_personal_payslip(recoverable):
    s=recoverable;before=(await debt(s))['books'][0]['state']
    for _ in range(2):
        r=await trial(s,period='2026-12');assert r.status_code==200,r.status_code
        d=await get_detail(s,r.json()['task_id']);p=d.annual_payroll_basis;allocation=p['sources']['allocation'];rec=p['sources']['recovery']
        assert d.gross_pay==450 and d.net_pay==d.tax==0
        assert allocation['applied_total']=='400.00' and allocation['carry_total']=='600.00'
        assert rec['annual_recovery_total']=='50.00' and rec['annual_recoveries'][0]['remaining_after']=='20.00'
        assert p['available_pay']=='400.00' and rec['available_pay']=='450.00'
        assert p['sources']['tax_adjustment']['result']['tax_income_reduction']=='0.00'
        assert (await debt(s))['books'][0]['state']==before
    tid=r.json()['task_id'];assert (await lock(s,tid)).status_code==200
    assert (await lock(s,tid)).json()['idempotent']
    value=(await debt(s))['books'][0]['state']
    assert value['balance']==dict(remaining='20.00',received='0.00',payroll_collected='50.00',cancelled='0.00') and len(value['events'])==1
    assert await original_november(s)==s.original_november
    async with s.factory() as db:
        state=await history(db,s.eid,2026);assert state['paid']==200 and state['carry']==600
        tax=await db.scalar(select(TaxLedger).where(TaxLedger.employee_id==s.eid,TaxLedger.tax_year==2026))
        assert tax.cumulative_income==650 and tax.cumulative_special_deduction==1200
    assert (await s.a.post(f'/api/v1/payroll/tasks/{tid}/issue-payslips',json={})).status_code==200
    assert (await patch_user(s.a,s.uid,dict(employee_id=s.eid))).status_code==200
    worker=await role_login(s,['portal:access'],{})
    own=await worker.get(f'/api/v1/payroll/my/payslips/{d.id}');assert own.status_code==200
    assert own.json()['annual_explanation']['recovery_total']=='50.00'
    assert own.json()['annual_explanation']['recovery_remaining']=='20.00'
    assert own.json()['annual_explanation']['recoveries']==[dict(original_period='2026-11',applied='50.00',remaining_after='20.00')]
    assert any(i['name']=='年度多发款本期扣回' and D(i['amount'])==50 for i in own.json()['items'])
    assert (await worker.get(f'/api/v1/payroll/details/{d.id}')).status_code==403


async def january(s):
    async with s.factory() as db:
        shift=await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id==s.eid).limit(1))
        for n in range(31):
            day=date(2027,1,1)+timedelta(days=n);db.add(ShiftSchedule(employee_id=s.eid,work_date=day,shift_id=shift))
            db.add_all([PunchRecord(employee_id=s.eid,work_date=day,punch_type=side,punch_minute=minute,source_system='csv',
                external_id=f'recovery-{s.eid}-{day}-{side}',content_hash='c'*64) for side,minute in [('punch_in',540),('punch_out',1080)]])
        source=await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.eid,PayrollTaxInput.period=='2026-11'))
        params={**source.parameters,'opening':{**{k:'0' for k in source.parameters['opening'] if k!='months_paid'},'months_paid':0}}
        db.add(PayrollTaxInput(employee_id=s.eid,period='2027-01',version=1,policy_id=source.policy_id,parameters=params,created_by=s.aid,reason='合成新年个税'))
        await db.commit()
    path=f'/api/v1/hr/employees/{s.eid}/salary-profiles';old=(await s.a.get(path)).json()
    r=await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json=dict(expected_configuration_token=old['configuration_token'],
        effective_from='2027-01-01',monthly_salary='800',annual_salary=None,annual_payout_mode='monthly',monthly_payout_ratio='1'))
    assert r.status_code==200
    async with s.factory() as db:
        extra=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='EXTRA'));extra.formula='0';await db.commit()
    r=await s.a.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],start_date='2027-01-01',end_date='2027-01-31'));assert r.status_code==200


@pytest.mark.asyncio
async def test_cross_year_future_profile_does_not_invalidate_prior_source_and_collects_earlier_month_first(recoverable):
    s=recoverable;r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await lock(s,r.json()['task_id'])).status_code==200
    await january(s)
    assert not (await debt(s))['books'][0]['source_changed']
    r=await trial(s,period='2027-01');assert r.status_code==200,r.status_code
    d=await get_detail(s,r.json()['task_id']);p=d.annual_payroll_basis
    assert d.gross_pay==800 and d.net_pay==0 and d.tax==0
    assert p['sources']['recovery']['annual_recovery_total']=='20.00'
    assert p['sources']['allocation']['applied_total']=='780.00' and p['sources']['allocation']['carry_total']=='420.00'
    assert (await lock(s,r.json()['task_id'])).status_code==200
    value=(await debt(s))['books'][0]['state']
    assert value['status']=='settled' and value['balance']['payroll_collected']=='70.00' and value['balance']['remaining']=='0.00' and len(value['events'])==2
    async with s.factory() as db:
        state=await history(db,s.eid,2027);assert state['paid']==0 and state['carry']==420
        taxes=list((await db.scalars(select(TaxLedger).where(TaxLedger.employee_id==s.eid).order_by(TaxLedger.tax_year))).all())
        assert [(t.tax_year,t.cumulative_income,t.cumulative_special_deduction) for t in taxes]==[(2026,D(650),D(1200)),(2027,D(800),D(600))]
    assert await original_november(s)==s.original_november


@pytest.mark.asyncio
async def test_cash_after_trial_rejects_old_lock_then_retrial_uses_only_remaining(recoverable):
    s=recoverable;r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await receipt(s,'30')).status_code==201
    assert (await lock(s,r.json()['task_id'])).status_code==409
    value=(await debt(s))['books'][0]['state'];assert value['balance']['remaining']=='40.00' and value['balance']['payroll_collected']=='0.00'
    r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await lock(s,r.json()['task_id'])).status_code==200
    value=(await debt(s))['books'][0]['state']
    assert value['balance']==dict(remaining='0.00',received='30.00',payroll_collected='40.00',cancelled='0.00')


@pytest.mark.asyncio
async def test_zero_available_adoption_records_zero_without_forgiving_debt(recoverable):
    s=recoverable
    async with s.factory() as db:
        extra=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='EXTRA'));extra.formula='0';await db.commit()
    r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await lock(s,r.json()['task_id'])).status_code==200
    value=(await debt(s))['books'][0]['state']
    assert value['balance']['remaining']=='70.00' and value['balance']['payroll_collected']=='0.00' and len(value['used_by_wages'])==1
    old=await debt(s)
    void=dict(expected_configuration_token=old['configuration_token'],request_key='void',action='cancel',amount='0',effective_period='2027-01',reason='不能作废已采用登记',reference='')
    assert (await s.a.post(f'{s.recovery_path}/{s.recovery_id}/events',json=void)).status_code==409


@pytest.mark.asyncio
async def test_missing_or_duplicated_recovery_formula_pauses_trial(recoverable):
    s=recoverable
    async with s.factory() as db:
        item=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='RECOVERY'));item.formula='0';await db.commit()
    assert (await trial(s,period='2026-12')).status_code==409
    async with s.factory() as db:
        item=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='RECOVERY'));item.formula='annual_overpayment_repayment'
        db.add(SalaryItem(scheme_id=s.schemes[0],code='DUPLICATE',name='重复年度扣回',formula='annual_overpayment_repayment',item_type='deduction'));await db.commit()
    assert (await trial(s,period='2026-12')).status_code==409


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['missing_event','changed_event','changed_wage'])
async def test_corrupt_adoption_links_pause_read_and_future_trial(recoverable,damage):
    s=recoverable;r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await lock(s,r.json()['task_id'])).status_code==200
    async with s.factory() as db:
        if damage=='missing_event':await db.execute(delete(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==s.eid))
        elif damage=='changed_event':
            event=await db.scalar(select(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==s.eid));event.event={**event.event,'amount':'51.00'}
        else:
            wage=await db.get(PayrollDetail,(await get_detail(s,r.json()['task_id'])).id);wage.annual_payroll_basis=None
        await db.commit()
    assert (await s.a.get(s.recovery_path,params={'year':2026})).status_code==409
    assert (await trial(s,period='2027-01')).status_code!=200


@pytest.mark.asyncio
async def test_lock_and_cash_waiting_cannot_both_use_old_balance(recoverable):
    s=recoverable;r=await trial(s,period='2026-12');assert r.status_code==200
    # 两个请求均在同一员工锁上真实等待；先保存者使另一份旧依据失效。
    value=await debt(s);cash=dict(expected_configuration_token=value['configuration_token'],request_key='race-cash',action='receipt',amount='10',
        effective_period='2026-12',reason='合成同时归还',reference='合成同时归还凭据')
    blocker=s.factory();await blocker.begin();from app.models.system import Employee
    await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    requests=[asyncio.create_task(lock(s,r.json()['task_id'])),asyncio.create_task(s.b.post(f'{s.recovery_path}/{s.recovery_id}/events',json=cash))]
    try:await wait_for_lock(s,2);assert all(not q.done() for q in requests)
    finally:
        await blocker.rollback();await blocker.close();results=await asyncio.wait_for(asyncio.gather(*requests),25)
    assert sorted(q.status_code for q in results) in [[200,409],[201,409]]
    value=(await debt(s))['books'][0]['state'];assert len(value['events'])==1
    assert D(value['balance']['payroll_collected'])+D(value['balance']['received']) in [D(10),D(50)]


@pytest.mark.asyncio
async def test_lock_failure_rolls_back_tax_wage_and_recovery_together(recoverable,monkeypatch):
    s=recoverable;r=await trial(s,period='2026-12');assert r.status_code==200
    from app.services import annual_recovery_payroll as service
    original=service.record_for_payroll
    simulated = []
    async def fail_after_collect(db,detail,proof,actor,*,ledger):
        await original(db,detail,proof,actor,ledger=ledger)
        assert await db.scalar(select(AnnualRecoveryEvent.id).where(
            AnnualRecoveryEvent.employee_id == s.eid, AnnualRecoveryEvent.registration_id == s.recovery_id))
        simulated.append(detail.period)
        from app.services.annual_payment_projection import AnnualPaymentError
        raise AnnualPaymentError('合成保存后故障')
    monkeypatch.setattr(service,'record_for_payroll',fail_after_collect)
    assert (await lock(s,r.json()['task_id'])).status_code==409
    assert simulated == ['2026-12']
    assert (await debt(s))['books'][0]['state']['balance']['remaining']=='70.00'
    async with s.factory() as db:
        assert list((await db.scalars(select(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==s.eid))).all())==[]
        assert (await db.scalar(select(TaxLedger).where(TaxLedger.employee_id==s.eid,TaxLedger.tax_year==2026))).cumulative_income==200
    assert (await get_detail(s,r.json()['task_id'])).status=='draft'


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['none','permission','display','scope'])
async def test_waiting_payroll_lock_respects_configured_role_revocation(recoverable,change):
    s=recoverable;r=await trial(s,period='2026-12');assert r.status_code==200
    worker=await role_login(s,['payroll:read','payroll:lock'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();from app.models.system import Employee
    await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    pending=asyncio.create_task(worker.post(f'/api/v1/payroll/tasks/{r.json()["task_id"]}/lock',json={}))
    try:
        await wait_for_lock(s,1)
        if change!='none':
            changes={'permission':dict(permission_codes=['payroll:read']),
                'display':dict(field_visibility={},expected_field_visibility={'payroll:view_amount':{'payroll':'visible'}}),
                'scope':dict(data_scope_type='self')}[change]
            assert (await patch_role(s.a,s.rid,changes)).status_code==200
    finally:
        await blocker.rollback();await blocker.close();result=await asyncio.wait_for(pending,25)
    assert result.status_code==(200 if change=='none' else 401)
    async with s.factory() as db:
        rows=list((await db.scalars(select(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id==s.eid))).all())
        assert len(rows)==(1 if change=='none' else 0)


@pytest.mark.asyncio
async def test_zero_actual_recovery_is_explicit_review_and_adopted_without_collecting(recoverable):
    s=recoverable;value=await debt(s)
    void=dict(expected_configuration_token=value['configuration_token'],request_key='void-unadopted',action='cancel',amount='0',
        effective_period='2026-12',reason='重新核对确实无需收回',reference='')
    assert (await s.a.post(f'{s.recovery_path}/{s.recovery_id}/events',json=void)).status_code==201
    await register(s,'zero-reviewed','0.00')
    r=await trial(s,period='2026-12');assert r.status_code==200
    d=await get_detail(s,r.json()['task_id'])
    assert d.annual_payroll_basis['sources']['recovery']['annual_recovery_total']=='0.00'
    assert d.annual_payroll_basis['sources']['allocation']['applied_total']=='450.00'
    assert (await lock(s,r.json()['task_id'])).status_code==200
    value=next(b['state'] for b in (await debt(s))['books'] if b['record_id']==s.recovery_id)
    assert value['registration']['receivable_amount']=='0.00' and value['registration']['gross_overpayment']=='100.00'
    assert value['balance']['received']==value['balance']['payroll_collected']=='0.00'
    assert len(value['used_by_wages'])==1 and len(value['events'])==1
