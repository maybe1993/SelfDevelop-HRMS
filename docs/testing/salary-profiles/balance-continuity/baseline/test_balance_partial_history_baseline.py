"""独立HTTP反例：后续工资只扣一部分时，核定/归还累计不能清零。"""
from decimal import Decimal as D
import pytest
from sqlalchemy import select
from app.models.payroll import SalaryItem
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api,december,trial,lock,get_detail
from tests.test_annual_balances_api import balances,body,recover_housing,social_balance

async def reviewed(s):
 assert (await s.a.post(s.balance_path,json=await body(s))).status_code==201
 await recover_housing(s)
 assert (await s.a.post(s.balance_path,json=await body(s,'waive','100','waive'))).status_code==201
 assert (await s.a.post(s.balance_path,json=await body(s,'receipt','200','cash','隔离归还凭据PARTIAL-001'))).status_code==201
 state=(await s.a.get(s.balance_path)).json()['state']
 assert (await social_balance(s))['received']=='200.00' and (await social_balance(s))['waived']=='100.00'
 return state

@pytest.mark.asyncio
async def test_review_before_following_wage_keeps_totals_control(balances):
 await reviewed(balances)

@pytest.mark.asyncio
async def test_partial_payroll_deduction_preserves_review_totals(balances):
 s=balances;before=await reviewed(s)
 old_social=next(r['source_id']for r in before['sources']if r['category']=='social_insurance')
 old_housing=next(r['source_id']for r in before['sources']if r['category']=='housing_fund')
 # 仅隔离构造后续在职工资：可扣50元，核对分次扣回；不是公司工资或计税方案验收。
 from app.models.system import Employee
 async with s.factory()as db:
  e=await db.get(Employee,s.eid);e.status='active';e.leave_date=None
  base=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[1],SalaryItem.code=='BASE'));base.formula='0'
  ann=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[1],SalaryItem.code=='ANN'));ann.taxable=False
  db.add(SalaryItem(scheme_id=s.schemes[1],code='FIXED',name='隔离可扣余额构造',formula='19950',item_type='deduction',calc_order=30));await db.commit()
 await december(s);r=await trial(s,index=1,period='2026-12');assert r.status_code==200,r.status_code
 detail=await get_detail(s,r.json()['task_id']);allocation=detail.annual_payroll_basis['sources']['allocation']
 assert D(allocation['applied_total'])==50 and D(allocation['carry_total'])==850
 assert (await lock(s,r.json()['task_id'])).status_code==200
 after=(await s.a.get(s.balance_path)).json()['state'];mapping={r['source_id']:r for r in after['balances']}
 assert mapping[old_social]['received']=='200.00','prior received and waived totals must survive partial payroll'
 assert mapping[old_social]['waived']=='100.00'
 assert mapping[old_social]['remaining']==mapping[old_social]['recoverable']=='200.00'
 assert mapping[old_housing]['remaining']==mapping[old_housing]['recoverable']=='50.00'
 assert mapping[old_housing]['payroll_collected']=='50.00'
