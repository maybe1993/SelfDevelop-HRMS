"""薪资档案历史与旧表单：使用正常登录、员工范围及真实数据库等待。"""
import asyncio
from decimal import Decimal
import pytest
import pytest_asyncio
from sqlalchemy import delete,select,text
from app.models.hr import SalaryProfile
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_personnel_field_visibility import personnel_state
from tests.test_insurance_piecework_visibility import role_login
from tests.rbac_client import patch_role

FULL={'payroll:view_amount':{'payroll':'visible'}}

@pytest_asyncio.fixture
async def salary_state(personnel_state):
    s=personnel_state
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(SalaryProfile).where(SalaryProfile.employee_id.in_([s.eid,s.other_eid])))
            await db.commit()

async def history(c,eid,**params):
    r=await c.get(f'/api/v1/hr/employees/{eid}/salary-profiles',params=params)
    assert r.status_code==200,r.status_code
    return r.json()

async def save(c,eid,**values):
    current=await history(c,eid)
    return await c.put(f'/api/v1/hr/employees/{eid}/salary-profile',json={
        'expected_configuration_token':current['configuration_token'],
        'effective_from':'2026-11-01','monthly_salary':'21750',**values})

@pytest.mark.asyncio
async def test_empty_history_token_binds_employee_and_preserves_zero(salary_state):
    s=salary_state;a=await history(s.a,s.eid);b=await history(s.a,s.other_eid)
    assert a['items']==[] and a['total']==0 and len(a['configuration_token'])==64
    assert a['configuration_token']!=b['configuration_token']
    wrong=await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json={
        'expected_configuration_token':b['configuration_token'],'effective_from':'2026-11-01','monthly_salary':0})
    assert wrong.status_code==409
    r=await save(s.a,s.eid,monthly_salary=None,annual_salary='120000',annual_payout_mode='bimonthly',monthly_payout_ratio=0)
    assert r.status_code==200
    row=(await history(s.a,s.eid))['items'][0]
    assert row['monthly_salary'] is None and Decimal(row['annual_salary'])==120000
    assert Decimal(row['monthly_payout_ratio'])==0

@pytest.mark.asyncio
async def test_history_masks_all_amounts_and_does_not_merge_approval_permission(salary_state):
    s=salary_state;assert (await save(s.a,s.eid,monthly_salary=0,annual_salary='120000',monthly_payout_ratio=0)).status_code==200
    reader=await role_login(s,['payroll:read','salary:write'],{})
    hidden=await history(reader,s.eid);row=hidden['items'][0]
    assert row['monthly_salary']==row['annual_salary']==row['monthly_payout_ratio']==row['annual_payout_mode']=='***'
    assert row['effective_from']=='2026-11-01' and row['status']=='active'
    denied=await reader.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json={
        'expected_configuration_token':hidden['configuration_token'],'effective_from':'2027-01-01','monthly_salary':1})
    assert denied.status_code==403 and denied.json()['permission']=='payroll:view_amount'
    visible=await role_login(s,['payroll:read'],FULL)
    assert (await reader.get(f'/api/v1/hr/employees/{s.eid}/salary-profiles')).status_code==401
    current=await history(visible,s.eid)
    assert Decimal(current['items'][0]['monthly_salary'])==0
    assert current['items'][0]['annual_payout_mode']=='monthly'
    denied=await visible.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json={
        'expected_configuration_token':current['configuration_token'],'effective_from':'2027-01-01','monthly_salary':1})
    assert denied.status_code==403 and denied.json()['permission']=='salary:write'
    approval=await role_login(s,['payroll:read'],{'payroll:view_amount':{'approval':'visible'}})
    assert (await history(approval,s.eid))['items'][0]['annual_salary']=='***'
    no_read=await role_login(s,['salary:write'],FULL)
    assert (await no_read.get(f'/api/v1/hr/employees/{s.eid}/salary-profiles')).status_code==403
    assert (await no_read.get('/api/v1/staff-options/salary-profiles')).status_code==403
    assert (await history(s.a,s.eid))['total']==1

@pytest.mark.asyncio
async def test_self_scope_blocks_foreign_read_and_write_even_with_valid_token(salary_state):
    s=salary_state;assert (await save(s.a,s.other_eid)).status_code==200
    foreign=await history(s.a,s.other_eid)
    assert (await patch_role(s.a,s.rid,{'data_scope_type':'self'})).status_code==200
    reader=await role_login(s,['payroll:read','salary:write'],FULL)
    people=await reader.get('/api/v1/staff-options/salary-profiles')
    assert people.status_code==200 and people.json()['total']==1
    assert [row['id'] for row in people.json()['items']]==[s.eid]
    assert (await reader.get(f'/api/v1/hr/employees/{s.other_eid}/salary-profiles')).status_code==404
    r=await reader.put(f'/api/v1/hr/employees/{s.other_eid}/salary-profile',json={
        'expected_configuration_token':foreign['configuration_token'],'effective_from':'2027-01-01','monthly_salary':1})
    assert r.status_code==404
    assert (await history(reader,s.eid))['total']==0
    assert (await history(s.a,s.other_eid))==foreign

@pytest.mark.asyncio
async def test_new_version_keeps_old_values_and_rejects_stale_or_missing_token(salary_state):
    s=salary_state;initial=await history(s.a,s.eid)
    first=await save(s.a,s.eid,effective_from='2027-01-01');assert first.status_code==200
    saved=(await history(s.a,s.eid))['items'][0]
    assert (await save(s.a,s.eid,effective_from='2026-12-01',monthly_salary='23000')).status_code==200
    current=await history(s.a,s.eid)
    assert current['items'][0]==saved and current['total']==2
    assert first.json()['configuration_token']!=current['configuration_token']
    for extra in [{},{'expected_configuration_token':initial['configuration_token']},
                  {'expected_configuration_token':first.json()['configuration_token']}]:
        r=await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json={
            'effective_from':'2027-02-01','monthly_salary':1,**extra})
        assert r.status_code==409
    assert (await history(s.a,s.eid))==current

@pytest.mark.asyncio
async def test_same_record_content_change_invalidates_old_form(salary_state):
    s=salary_state;assert (await save(s.a,s.eid)).status_code==200
    old=await history(s.a,s.eid)
    async with s.factory() as db:
        row=await db.get(SalaryProfile,old['items'][0]['id']);row.monthly_salary=Decimal('25000');await db.commit()
    r=await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json={
        'expected_configuration_token':old['configuration_token'],'effective_from':'2027-01-01','monthly_salary':1})
    assert r.status_code==409
    current=await history(s.a,s.eid);assert current['total']==1 and Decimal(current['items'][0]['monthly_salary'])==25000
    assert current['configuration_token']!=old['configuration_token']

@pytest.mark.asyncio
async def test_history_pages_have_stable_order_and_current_configuration(salary_state):
    s=salary_state
    for amount in ['100','200','300']:assert (await save(s.a,s.eid,monthly_salary=amount)).status_code==200
    pages=[await history(s.a,s.eid,page=n,page_size=1) for n in [1,2,3,4]]
    assert [p['total'] for p in pages]==[3]*4 and pages[-1]['items']==[]
    assert len({p['configuration_token'] for p in pages})==1
    assert [Decimal(p['items'][0]['monthly_salary']) for p in pages[:3]]==[300,200,100]

@pytest.mark.asyncio
async def test_two_old_forms_really_wait_then_only_one_saves(salary_state):
    s=salary_state
    assert (await patch_role(s.a,s.rid,{'data_scope_type':'self'})).status_code==200
    other=await role_login(s,['payroll:read','salary:write'],FULL)
    assert (await other.get('/api/v1/auth/me')).json()['user_id']!=(await s.a.get('/api/v1/auth/me')).json()['user_id']
    token=(await history(s.a,s.eid))['configuration_token']
    blocker=s.factory();await blocker.begin()
    await blocker.execute(select(Employee.id).where(Employee.id==s.eid).with_for_update())
    tasks=[]
    try:
        for c,amount in [(s.a,100),(other,200)]:
            tasks.append(asyncio.create_task(c.put(f'/api/v1/hr/employees/{s.eid}/salary-profile',json={
                'expected_configuration_token':token,'effective_from':'2026-11-01','monthly_salary':amount})))
        async def wait_for_both():
            for _ in range(200):
                async with s.factory() as db:
                    waiting=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query ILIKE '%employee%FOR%UPDATE%'"))
                if waiting>=2:return
                await asyncio.sleep(.025)
            raise AssertionError('两笔薪资档案保存没有实际进入等待')
        await asyncio.wait_for(wait_for_both(),10)
        assert not any(t.done() for t in tasks)
    finally:
        await blocker.rollback();await blocker.close()
        responses=await asyncio.gather(*tasks,return_exceptions=True)
    assert sorted(r.status_code for r in responses)==[200,409]
    current=await history(s.a,s.eid);assert current['total']==1
