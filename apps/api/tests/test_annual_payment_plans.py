"""逐人年度计划，正常登录和真实等待，不改历史工资。"""
import asyncio
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from app.models.annual_payment import AnnualPaymentPlan
from app.models.system import Employee
from tests.test_salary_profile_history import salary_state, save, FULL
from tests.test_personnel_field_visibility import personnel_state
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role
from tests.test_salary_profile_waiting_access import (
    read_after_payroll_read_revocation, revoke_payroll_read_while_waiting,
)


@pytest_asyncio.fixture
async def annual_state(salary_state):
    s = salary_state
    try:
        assert (await save(s.a, s.eid, monthly_salary=None, annual_salary='120000')).status_code == 200
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id.in_([s.eid, s.other_eid])))
            await db.commit()


def url(eid):
    return f'/api/v1/hr/employees/{eid}/annual-payment-plans?year=2026'


async def history(c, eid):
    r = await c.get(url(eid))
    assert r.status_code == 200, r.status_code
    return r.json()


def payload(token, **changes):
    return dict(expected_configuration_token=token,
                month_ratios=[dict(month=3, ratio='.2'), dict(month=7, ratio='.3'), dict(month=11, ratio='.5')],
                reason='年度发放月份核对', **changes)


@pytest.mark.asyncio
async def test_custom_months_keep_history_and_reject_old_forms(annual_state):
    s=annual_state; old=await history(s.a,s.eid)
    r=await s.a.post(url(s.eid),json=payload(old['configuration_token']))
    assert r.status_code==201
    current=await history(s.a,s.eid)
    assert current['total']==1 and current['items'][0]['month_ratios']==[
        dict(month=3,ratio='0.2'),dict(month=7,ratio='0.3'),dict(month=11,ratio='0.5')]
    assert current['items'][0]['salary_profiles'] and current['payroll_integration'] is True
    assert (await s.a.post(url(s.eid),json=payload(old['configuration_token']))).status_code==409
    second=payload(current['configuration_token']);second['month_ratios']=[dict(month=5,ratio='1')]
    assert (await s.a.post(url(s.eid),json=second)).status_code==201
    after=await history(s.a,s.eid)
    assert after['total']==2 and after['items'][1]==current['items'][0]


@pytest.mark.asyncio
async def test_bad_months_and_proportions_save_nothing(annual_state):
    s=annual_state;old=await history(s.a,s.eid)
    for ratios in [[],[dict(month=3,ratio='.5')],[dict(month=3,ratio='.5')]*2,
                   [dict(month=13,ratio='1')],[dict(month=3,ratio='NaN')],
                   [dict(month=3,ratio='0')],[dict(month=3,ratio='1.1')]]:
        body=payload(old['configuration_token']);body['month_ratios']=ratios
        assert (await s.a.post(url(s.eid),json=body)).status_code==422
    body=payload(old['configuration_token']);body['reason']='  '
    assert (await s.a.post(url(s.eid),json=body)).status_code==422
    assert await history(s.a,s.eid)==old


@pytest.mark.asyncio
async def test_salary_change_invalidates_plan_form_and_marks_old_basis(annual_state):
    s=annual_state;old=await history(s.a,s.eid)
    assert (await s.a.post(url(s.eid),json=payload(old['configuration_token']))).status_code==201
    before=await history(s.a,s.eid)
    assert (await save(s.a,s.eid,monthly_salary=None,annual_salary='144000',effective_from='2026-12-01')).status_code==200
    assert (await s.a.post(url(s.eid),json=payload(before['configuration_token']))).status_code==409
    after=await history(s.a,s.eid)
    assert after['total']==1 and after['items'][0]['salary_source_changed'] is True
    assert after['items'][0]['salary_profiles']==before['items'][0]['salary_profiles']


@pytest.mark.asyncio
async def test_employee_year_token_and_missing_salary(annual_state):
    s=annual_state
    own=await history(s.a,s.eid)
    other=await history(s.a,s.other_eid)
    another=await s.a.get(f'/api/v1/hr/employees/{s.eid}/annual-payment-plans?year=2027')
    assert another.status_code==200
    assert len({own['configuration_token'],other['configuration_token'],another.json()['configuration_token']})==3
    assert (await s.a.post(url(s.eid),json=payload(other['configuration_token']))).status_code==409
    assert (await s.a.post(url(s.other_eid),json=payload(other['configuration_token']))).status_code==409
    assert (await history(s.a,s.other_eid))==other


@pytest.mark.asyncio
async def test_modified_saved_basis_requires_review(annual_state):
    s=annual_state;old=await history(s.a,s.eid)
    r=await s.a.post(url(s.eid),json=payload(old['configuration_token']))
    assert r.status_code==201
    async with s.factory() as db:
        row=await db.get(AnnualPaymentPlan,r.json()['id'])
        row.month_ratios=[dict(month=12,ratio='1')]
        await db.commit()
    assert (await s.a.get(url(s.eid))).status_code==409
    assert (await s.a.post(url(s.eid),json=payload(old['configuration_token']))).status_code==409


@pytest.mark.asyncio
async def test_function_amount_and_self_scope_are_separate(annual_state):
    s=annual_state;token=(await history(s.a,s.eid))['configuration_token']
    assert (await s.a.post(url(s.eid),json=payload(token))).status_code==201
    reader=await role_login(s,['payroll:read','salary:write'],{})
    hidden=await history(reader,s.eid)
    assert hidden['amounts_hidden'] is True
    assert all(hidden['items'][0][k]=='***' for k in ['month_ratios','salary_profiles','reason'])
    assert (await reader.post(url(s.eid),json=payload(hidden['configuration_token']))).status_code==403
    readonly=await role_login(s,['payroll:read'],FULL)
    assert (await readonly.post(url(s.eid),json=payload(hidden['configuration_token']))).status_code==403
    approval=await role_login(s,['payroll:read'],{'payroll:view_amount':{'approval':'visible'}})
    assert (await history(approval,s.eid))['items'][0]['salary_profiles']=='***'
    assert (await patch_role(s.a,s.rid,{'data_scope_type':'self'})).status_code==200
    own=await role_login(s,['payroll:read','salary:write'],FULL)
    assert (await own.get(url(s.other_eid))).status_code==404
    assert (await own.post(url(s.other_eid),json=payload(hidden['configuration_token']))).status_code==404
    no_read=await role_login(s,['salary:write'],FULL)
    assert (await no_read.get(url(s.eid))).status_code==403


async def wait_for_employee_lock(s, count):
    for _ in range(200):
        async with s.factory() as db:
            waiting=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
        if waiting>=count:return
        await asyncio.sleep(.025)
    raise AssertionError('年度计划保存没有实际进入员工档案等待')


@pytest.mark.asyncio
async def test_two_different_editors_wait_only_one_plan_is_saved(annual_state):
    s=annual_state
    assert (await patch_role(s.a,s.rid,{'data_scope_type':'self'})).status_code==200
    other=await role_login(s,['payroll:read','salary:write'],FULL)
    assert (await other.get('/api/v1/auth/me')).json()['user_id']!=(await s.a.get('/api/v1/auth/me')).json()['user_id']
    token=(await history(s.a,s.eid))['configuration_token']
    blocker=s.factory();await blocker.begin()
    await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    tasks=[]
    try:
        tasks=[asyncio.create_task(c.post(url(s.eid),json=payload(token))) for c in [s.a,other]]
        await asyncio.wait_for(wait_for_employee_lock(s,2),10)
        assert not any(t.done() for t in tasks)
    finally:
        await blocker.rollback();await blocker.close()
        responses=await asyncio.gather(*tasks,return_exceptions=True)
    assert sorted(r.status_code for r in responses)==[201,409]
    assert (await history(s.a,s.eid))['total']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('revoke', [False, True, 'payroll_read'])
async def test_waiting_plan_save_rechecks_login(annual_state,revoke):
    s=annual_state
    assert (await patch_role(s.a,s.rid,{'data_scope_type':'self'})).status_code==200
    worker=await role_login(s,['payroll:read','salary:write'],FULL)
    token=(await history(worker,s.eid))['configuration_token']
    if revoke == 'payroll_read':
        before = await history(s.a, s.eid)
    blocker=s.factory();await blocker.begin()
    await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    task=asyncio.create_task(worker.post(url(s.eid),json=payload(token)))
    try:
        await asyncio.wait_for(wait_for_employee_lock(s,1),10)
        assert not task.done()
        if revoke == 'payroll_read':
            await revoke_payroll_read_while_waiting(s, blocker, task, 'salary:write')
        elif revoke:
            assert (await patch_role(s.a,s.rid,{'permission_codes':['payroll:read']})).status_code==200
    finally:
        await blocker.rollback();await blocker.close();result=await task
    assert result.status_code==(401 if revoke else 201)
    assert (await history(s.a,s.eid))['total']==(0 if revoke else 1)
    if revoke == 'payroll_read':
        reader = await read_after_payroll_read_revocation(s, worker, 'salary:write')
        assert await history(reader, s.eid) == before
