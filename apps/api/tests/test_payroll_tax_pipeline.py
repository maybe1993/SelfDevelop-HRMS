"""通过实际工资接口核对已有个税引擎是否真正被采用；只用隔离资料。"""
from decimal import Decimal as D
import pytest
from sqlalchemy import select
from app.models.payroll import PayrollDetail, TaxLedger
from app.services.payroll_tax import TaxInput, TaxLedgerState, compute_tax
from tests.test_payroll_transactions import accounts, payroll_transactions
from app.models.payroll_tax_config import PayrollTaxInput
from copy import deepcopy


@pytest.mark.asyncio
async def test_actual_payroll_calculation_uses_tax_engine_without_writing_ledger(payroll_transactions):
    s=payroll_transactions
    # 重新调用实际试算入口，覆盖事务专项准备的合成税额。
    r=await s.a.post('/api/v1/payroll/calculate',json={'period':'2026-11','scheme_id':s.schemes[0],'employee_ids':[s.eid]})
    assert r.status_code==200,r.text
    async with s.factory() as db:
        detail=(await db.execute(select(PayrollDetail).where(PayrollDetail.task_id==r.json()['task_id']))).scalar_one()
        ledger=(await db.execute(select(TaxLedger).where(TaxLedger.employee_id==s.eid))).scalar_one_or_none()
        assert ledger is None, '试算不能写个税台账'
        expected=compute_tax(TaxInput(income=detail.taxable_income,
            special_deduction=detail.si_employee+detail.hf_employee,month_index=1),TaxLedgerState(tax_year=2026)).month_tax
        assert expected>D('0'), '必须使用会产生非零个税的样本，不能以零税额掩盖未接入'
        assert detail.tax==expected, f'实际工资个税{detail.tax}，已有引擎按同一输入计算为{expected}'
        assert D(r.json()['total_tax'])==expected
        assert detail.tax==D('6920') and detail.net_pay==D('92480'), '新入职1个月、收入10万、个人社保公积金600的手算对照'


@pytest.mark.asyncio
async def test_new_tax_input_refuses_old_draft_then_retrial_keeps_history(payroll_transactions):
    s=payroll_transactions
    async with s.factory() as db:
        original=(await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.eid))).scalar_one()
        data=deepcopy(original.parameters);data['special_additional']['housing_rent']='1000'
        prior_id=original.id;policy_id=original.policy_id
    r=await s.a.post('/api/v1/payroll/tax/inputs',json=dict(employee_id=s.eid,period='2026-11',policy_id=policy_id,parameters=data,reason='核对本月住房租金扣除'))
    assert r.status_code==201 and r.json()['version']==2,r.text
    denied=await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})
    assert denied.status_code==409 and denied.json()['code']=='PAYROLL_TAX_CHANGED'
    r=await s.retrial(0);assert r.status_code==200 and D(r.json()['total_tax'])==D('6820')
    assert (await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})).status_code==200
    async with s.factory() as db:
        old=await db.get(PayrollTaxInput,prior_id)
        assert old.parameters['special_additional']['housing_rent']=='0'


@pytest.mark.asyncio
async def test_readonly_cannot_create_tax_inputs_or_see_other_employee(payroll_transactions):
    s=payroll_transactions;c,r=await s.login();assert r.status_code==200
    before=(await s.a.get('/api/v1/payroll/tax/policies')).json()['total']
    for path,body in [('/policies',{'name':'禁止新增','effective_from':'2026-01-01','parameters':{},'source':'测试'}),
                      ('/inputs',{'employee_id':s.eid,'period':'2026-11','policy_id':1,'parameters':{},'reason':'禁止新增'})]:
        assert (await c.post('/api/v1/payroll/tax'+path,json=body)).status_code==403
    assert (await c.get(f'/api/v1/payroll/tax/employees/{s.eid}/basis?period=2026-11')).status_code==403
    assert (await s.a.get('/api/v1/payroll/tax/policies')).json()['total']==before


@pytest.mark.asyncio
async def test_tax_profile_requires_explicit_opening_not_silent_zero(payroll_transactions):
    s=payroll_transactions
    async with s.factory() as db:
        old=(await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.eid))).scalar_one()
        data=deepcopy(old.parameters);data['opening']=None;pid=old.policy_id
    r=await s.a.post('/api/v1/payroll/tax/inputs',json=dict(employee_id=s.eid,period='2026-11',policy_id=pid,parameters=data,reason='不能把缺历史当零'))
    assert r.status_code==201
    r=await s.retrial(0);assert r.status_code==404 and '历史累计尚未核对' in r.json()['message']


@pytest.mark.parametrize('change', ['gap','overlap','rate','quick','first','last'])
def test_invalid_tax_brackets_rejected_before_saving(change):
    from app.services.payroll_tax_settlement import policy_parameters,TaxSettlementError
    from app.services.payroll_tax import TAX_BRACKETS
    data=dict(monthly_threshold='5000',brackets=[dict(lower=str(x.lower),upper=str(x.upper) if x.upper is not None else None,rate=str(x.rate),quick_deduction=str(x.quick_deduction)) for x in TAX_BRACKETS])
    if change=='gap':data['brackets'][1]['lower']='36001'
    if change=='overlap':data['brackets'][1]['lower']='35999'
    if change=='rate':data['brackets'][1]['rate']='-1'
    if change=='quick':data['brackets'][1]['quick_deduction']='0'
    if change=='first':data['brackets'][0]['lower']='1'
    if change=='last':data['brackets'][-1]['upper']='1000000'
    with pytest.raises(TaxSettlementError):policy_parameters(data)
