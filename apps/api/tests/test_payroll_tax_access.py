"""个税配置真实接口：功能权限、员工范围、追加版本和无效资料保护。"""
from copy import deepcopy
import pytest
from sqlalchemy import select,func
from tests.test_hs01_scope import sample,MATRIX
from app.models.payroll_tax_config import PayrollTaxInput,PayrollTaxPolicy


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices',MATRIX)
async def test_tax_inputs_and_basis_follow_employee_scope(sample,scope,indices):
    s=sample;s.set_scope(scope,[s.departments[1].id] if scope=='dept_custom' else [],permissions=frozenset({'payroll:read'}))
    r=await s.client.get('/api/v1/payroll/tax/inputs?period=2026-11');assert r.status_code==200
    assert r.json()['total']==len(indices)
    assert {x['employee_id'] for x in r.json()['items']}=={s.people[i].id for i in indices}
    assert all(x['employee_no'] and x['employee_name'] for x in r.json()['items'])
    for i,person in enumerate(s.people):
        assert (await s.client.get(f'/api/v1/payroll/tax/employees/{person.id}/basis?period=2026-11')).status_code==(200 if i in indices else 404)
    assert (await s.client.get('/api/v1/staff-options/payroll-tax')).status_code==403
    assert (await s.client.post('/api/v1/payroll/tax/inputs',json={'employee_id':s.people[0].id,'period':'2026-11','policy_id':1,'parameters':{},'reason':'只读不能改'})).status_code==403


@pytest.mark.asyncio
async def test_valid_policy_and_monthly_input_append_without_overwriting(sample):
    s=sample;s.set_scope('company',superuser=True)
    old=(await s.db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.people[0].id,PayrollTaxInput.period=='2026-11'))).scalar_one()
    old_values=deepcopy(old.parameters);original=await s.db.get(PayrollTaxPolicy,old.policy_id)
    params=deepcopy(original.parameters);params['monthly_threshold']='6000'
    r=await s.client.post('/api/v1/payroll/tax/policies',json={'name':'合成新政策','effective_from':'2026-01-01','parameters':params,'source':'人工核对合成政策'})
    assert r.status_code==201,r.text;pid=r.json()['id']
    body={'employee_id':s.people[0].id,'period':'2026-11','policy_id':pid,'parameters':old_values,'reason':'明确采用新参数'}
    r=await s.client.post('/api/v1/payroll/tax/inputs',json=body);assert r.status_code==201 and r.json()['version']==2
    rid=r.json()['id'];again=await s.client.post('/api/v1/payroll/tax/inputs',json=body)
    assert again.status_code==201 and again.json()['unchanged'] and again.json()['id']==rid
    await s.db.refresh(old);assert old.parameters==old_values and old.policy_id==original.id
    assert original.parameters['monthly_threshold']=='5000'


@pytest.mark.asyncio
@pytest.mark.parametrize('case',['tax_method','missing_opening_field','negative','nan','double_housing','serious_illness'])
async def test_invalid_monthly_inputs_do_not_append_or_change_previous(sample,case):
    s=sample;s.set_scope('company',superuser=True)
    old=(await s.db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.people[0].id,PayrollTaxInput.period=='2026-11'))).scalar_one()
    before=deepcopy(old.parameters);data=deepcopy(before)
    if case=='tax_method':data['tax_method']='not-supported'
    if case=='missing_opening_field':data['opening'].pop('cumulative_tax_paid')
    if case=='negative':data['other_deduction']='-1'
    if case=='nan':data['other_deduction']='NaN'
    if case=='double_housing':data['special_additional'].update(housing_rent='1000',housing_loan_interest='1000')
    if case=='serious_illness':data['special_additional']['serious_illness']='1000'
    count=(await s.db.execute(select(func.count(PayrollTaxInput.id)))).scalar_one()
    r=await s.client.post('/api/v1/payroll/tax/inputs',json={'employee_id':old.employee_id,'period':old.period,'policy_id':old.policy_id,'parameters':data,'reason':'不能保存错误资料'})
    assert r.status_code==404,r.text
    assert (await s.db.execute(select(func.count(PayrollTaxInput.id)))).scalar_one()==count
    await s.db.refresh(old);assert old.parameters==before


@pytest.mark.asyncio
async def test_tax_maintenance_permission_does_not_expand_employee_scope(sample):
    s=sample;s.set_scope('self',permissions=frozenset({'payroll:write'}))
    r=await s.client.get('/api/v1/staff-options/payroll-tax');assert r.status_code==200 and r.json()['total']==1
    old=(await s.db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.people[0].id,PayrollTaxInput.period=='2026-11'))).scalar_one()
    count=(await s.db.execute(select(func.count(PayrollTaxInput.id)))).scalar_one()
    r=await s.client.post('/api/v1/payroll/tax/inputs',json={'employee_id':s.people[3].id,'period':'2026-11','policy_id':old.policy_id,'parameters':old.parameters,'reason':'不能处理他人'})
    assert r.status_code==404
    assert (await s.db.execute(select(func.count(PayrollTaxInput.id)))).scalar_one()==count
