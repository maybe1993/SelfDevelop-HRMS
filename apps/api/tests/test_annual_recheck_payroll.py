"""服务器真实工资重新核定、原款退还及角色保护，不改正式资料。"""
import asyncio
from copy import deepcopy
from decimal import Decimal as D
import pytest
from sqlalchemy import select
from app.models.annual_recovery import AnnualRecoveryEvent
from app.models.payroll import SalaryItem,TaxLedger,PayrollDetail
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api,plan,trial,lock,get_detail
from tests.test_annual_recovery_payroll import recoverable,debt,receipt,original_november,january
from tests.test_annual_recoveries_api import original_wages, salary, state, wait_for_lock
from tests.test_salary_profile_waiting_access import (
    read_after_payroll_read_revocation, revoke_payroll_read_while_waiting,
)
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role,patch_user


async def body(s,key='recheck',amount='40',period='2026-12'):
    value=await debt(s)
    return dict(expected_configuration_token=value['configuration_token'],request_key=key,
        receivable_amount=amount,effective_period=period,reason='补齐资料后重新核对',verification_basis='已分别核对原税款和个人缴费，确认实际需收回金额')


def path(s):return f'{s.recovery_path}/{s.recovery_id}/recheck'


async def configure(s,extra='2000'):
    async with s.factory() as db:
        for sid in s.schemes:
            item=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==sid,SalaryItem.code=='EXTRA'));item.formula=extra
            db.add(SalaryItem(scheme_id=sid,code='REFUND',name='年度多收款本期退还',formula='-annual_recovery_refund',item_type='deduction',allow_negative=True,calc_order=35))
        await db.commit()


async def reviewed(s,amount='40',extra='2000'):
    await configure(s,extra);assert (await receipt(s,'60')).status_code==201
    b=await body(s,amount=amount);r=await s.a.post(path(s),json=b);assert r.status_code==201,r.status_code
    return b


@pytest.mark.asyncio
async def test_recheck_cash_sixty_due_forty_refunds_twenty_once_without_changing_tax_or_old_wage(recoverable):
    s=recoverable;before=(await debt(s))['books'][0]['state']['registration'];b=await reviewed(s)
    assert (await s.a.post(path(s),json=b)).json()['idempotent']
    assert (await s.a.post(path(s),json=b|{'receivable_amount':'39'})).status_code==409
    state=(await debt(s))['books'][0]['state']
    assert state['registration']==before and state['assessment']['receivable_amount']=='40.00'
    assert state['balance']['received']=='60.00' and state['balance']['refund_due']=='20.00'
    r=await trial(s,period='2026-12');assert r.status_code==200,r.status_code
    d=await get_detail(s,r.json()['task_id']);p=d.annual_payroll_basis;refund=p['sources']['recovery']
    assert d.gross_pay==2000 and d.taxable_income==2000 and d.tax==0 and d.net_pay==1020
    assert refund['annual_refund_total']=='20.00' and refund['annual_recovery_total']=='0.00'
    assert refund['annual_refunds'][0]['amount']=='20.00' and p['sources']['allocation']['applied_total']=='1000.00'
    assert (await debt(s))['books'][0]['state']==state
    tid=r.json()['task_id'];assert (await lock(s,tid)).status_code==200
    assert (await lock(s,tid)).json()['idempotent']
    after=(await debt(s))['books'][0]['state']
    assert after['status']=='settled' and after['balance']['received']=='60.00' and after['balance']['payroll_refunded']=='20.00'
    assert len(after['events'])==3 and after['events'][-1]['action']=='payroll_refund'
    assert await original_november(s)==s.original_november
    async with s.factory() as db:
        tax=await db.scalar(select(TaxLedger).where(TaxLedger.employee_id==s.eid,TaxLedger.tax_year==2026))
        assert tax.cumulative_income==2200 and tax.cumulative_special_deduction==1200
    assert (await s.a.post(f'/api/v1/payroll/tasks/{tid}/issue-payslips',json={})).status_code==200
    assert (await patch_user(s.a,s.uid,dict(employee_id=s.eid))).status_code==200
    worker=await role_login(s,['portal:access'],{})
    own=await worker.get(f'/api/v1/payroll/my/payslips/{d.id}');assert own.status_code==200
    assert own.json()['annual_explanation']['annual_refund_total']=='20.00'
    assert any(i['name']=='年度多收款本期退还' and D(i['amount'])==-20 for i in own.json()['items'])
    assert (await worker.get(f'/api/v1/payroll/details/{d.id}')).status_code==403


@pytest.mark.asyncio
async def test_zero_regular_wage_refund_is_preserved_and_original_debts_remain_separate(recoverable):
    s=recoverable;await reviewed(s,extra='0')
    r=await trial(s,period='2026-12');assert r.status_code==200
    d=await get_detail(s,r.json()['task_id']);p=d.annual_payroll_basis
    assert d.gross_pay==d.taxable_income==d.tax==d.net_pay==0
    assert p['sources']['recovery']['annual_refund_total']=='20.00'
    assert p['sources']['allocation']['applied_total']=='20.00' and p['sources']['allocation']['carry_total']=='980.00'
    assert (await lock(s,r.json()['task_id'])).status_code==200
    assert (await debt(s))['books'][0]['state']['balance']['payroll_refunded']=='20.00'


@pytest.mark.asyncio
async def test_changed_salary_can_remove_overpayment_and_later_normal_annual_payout_keeps_origin_valid(recoverable):
    s=recoverable;await configure(s,'450');assert (await receipt(s,'60')).status_code==201
    await salary(s,'1500');await plan(s,[dict(month=12,ratio='1')])
    before=await debt(s);assert before['books'][0]['source_changed'] and before['candidates']==[]
    assert before['books'][0]['recheck_basis']['source_overpayment']=='0.00'
    assert (await s.a.post(path(s),json=await body(s,amount='0'))).status_code==201
    state=(await debt(s))['books'][0]['state'];assert state['balance']['refund_due']=='60.00'
    r=await trial(s,period='2026-12');assert r.status_code==200,r.json()
    d=await get_detail(s,r.json()['task_id']);assert d.annual_payroll_basis['concentrated_amount']=='50.00'
    assert (await lock(s,r.json()['task_id'])).status_code==200
    value=await debt(s);assert not value['books'][0]['source_changed'] and value['books'][0]['state']['balance']['payroll_refunded']=='60.00'
    assert value['books'][0]['state']['registration']['annual_paid']=='200.00'
    await january(s)
    r=await trial(s,period='2027-01');assert r.status_code==200,r.status_code
    assert (await get_detail(s,r.json()['task_id'])).annual_payroll_basis['sources']['recovery']['annual_refund_total']=='0.00'
    assert await original_november(s)==s.original_november


@pytest.mark.asyncio
async def test_new_review_invalidates_old_draft_before_refund_and_retrial_uses_new_amount(recoverable):
    s=recoverable;await reviewed(s);r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await s.a.post(path(s),json=await body(s,'lower','30'))).status_code==201
    assert (await lock(s,r.json()['task_id'])).status_code==409
    assert (await debt(s))['books'][0]['state']['balance']['payroll_refunded']=='0.00'
    r=await trial(s,period='2026-12');assert r.status_code==200
    assert (await get_detail(s,r.json()['task_id'])).net_pay==1030
    assert (await lock(s,r.json()['task_id'])).status_code==200
    assert (await debt(s))['books'][0]['state']['balance']['payroll_refunded']=='30.00'


@pytest.mark.asyncio
async def test_readonly_hidden_wrong_scope_and_fake_payroll_cannot_recheck(recoverable):
    s=recoverable;b=await body(s)
    reader=await role_login(s,['payroll:read'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await reader.post(path(s),json=b)).status_code==403
    hidden=await role_login(s,['payroll:read','payroll:adjust'],{})
    value=(await hidden.get(s.recovery_path,params={'year':2026})).json()
    assert value['amounts_hidden'] and value['books']==value['candidates']==[]
    assert (await hidden.post(path(s),json=b)).status_code==403
    assert (await patch_role(s.a,s.rid,dict(data_scope_type='self'))).status_code==200
    limited=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    assert (await limited.post(path(s),json=b)).status_code==404
    assert (await s.a.post(path(s),json=b|{'request_key':'payroll:fake'})).status_code==409
    assert (await s.a.post(f'{s.recovery_path}/{s.recovery_id}/events',json=dict(expected_configuration_token=b['expected_configuration_token'],request_key='fake',action='payroll_refund',amount='20',effective_period='2026-12',reason='伪造工资',reference='fake'))).status_code==422


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['locked','excess','stale','missing','unknown'])
async def test_invalid_recheck_does_not_change_original_wages_or_history(recoverable,change):
    s=recoverable;b=await body(s);target=path(s)
    if change=='locked':b['effective_period']='2026-11'
    elif change=='excess':b['receivable_amount']='101'
    elif change=='stale':b['expected_configuration_token']='0'*64
    elif change=='missing':b['verification_basis']='***'
    else:target=f'{s.recovery_path}/{s.recovery_id+999999}/recheck'
    assert (await s.a.post(target,json=b)).status_code==(404 if change=='unknown' else 409)
    assert (await debt(s))['books'][0]['state']['events']==[]
    assert await original_november(s)==s.original_november


@pytest.mark.asyncio
async def test_different_operators_waiting_only_one_recheck_saved(recoverable):
    s=recoverable;b=await body(s)
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    pending=[asyncio.create_task(s.a.post(path(s),json=b)),asyncio.create_task(worker.post(path(s),json=b|{'request_key':'other','receivable_amount':'35'}))]
    try:await wait_for_lock(s,2);assert all(not p.done() for p in pending)
    finally:
        await blocker.rollback();await blocker.close();results=await asyncio.wait_for(asyncio.gather(*pending),25)
    assert sorted(r.status_code for r in results)==[201,409]
    assert len((await debt(s))['books'][0]['state']['events'])==1


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['none', 'permission', 'display', 'scope', 'payroll_read'])
async def test_waiting_recheck_respects_latest_role(recoverable,change):
    s=recoverable;b=await body(s)
    if change == 'payroll_read':
        before = await state(s)
        protected = await original_wages(s)
    worker=await role_login(s,['payroll:read','payroll:adjust'],{'payroll:view_amount':{'payroll':'visible'}})
    blocker=s.factory();await blocker.begin();await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    pending=asyncio.create_task(worker.post(path(s),json=b))
    try:
        await wait_for_lock(s,1)
        if change == 'payroll_read':
            await revoke_payroll_read_while_waiting(s, blocker, pending, 'payroll:adjust')
        elif change!='none':
            values={'permission':dict(permission_codes=['payroll:read']),'display':dict(field_visibility={},expected_field_visibility={'payroll:view_amount':{'payroll':'visible'}}),'scope':dict(data_scope_type='self')}[change]
            assert (await patch_role(s.a,s.rid,values)).status_code==200
    finally:
        await blocker.rollback();await blocker.close();result=await asyncio.wait_for(pending,25)
    assert result.status_code==(201 if change=='none' else 401)
    assert len((await debt(s))['books'][0]['state']['events'])==(1 if change=='none' else 0)
    if change == 'payroll_read':
        reader = await read_after_payroll_read_revocation(s, worker, 'payroll:adjust')
        assert await state(s, reader) == before
        assert await original_wages(s) == protected


@pytest.mark.asyncio
async def test_refund_lock_failure_rolls_back_refund_and_tax_together(recoverable,monkeypatch):
    s=recoverable;await reviewed(s);r=await trial(s,period='2026-12');assert r.status_code==200
    import app.services.annual_recovery_payroll as module
    from app.api.auth import ApiError
    original=module.record_for_payroll
    async def fail(*args,**kwargs):
        await original(*args,**kwargs);raise ApiError('SYNTHETIC_REFUND_FAILURE','合成退还后失败',409)
    monkeypatch.setattr(module,'record_for_payroll',fail)
    assert (await lock(s,r.json()['task_id'])).status_code==409
    value=(await debt(s))['books'][0]['state'];assert value['balance']['refund_due']=='20.00' and value['balance']['payroll_refunded']=='0.00'
    async with s.factory() as db:
        assert (await db.scalar(select(TaxLedger).where(TaxLedger.employee_id==s.eid,TaxLedger.tax_year==2026))).cumulative_income==200
    assert (await get_detail(s,r.json()['task_id'])).status=='draft'
