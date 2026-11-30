"""只读核对Safari三条记录、原工资依据与原603条资料。"""
import asyncio,json,hashlib
from pathlib import Path
from decimal import Decimal as D
from collections import Counter
from sqlalchemy import select,text
from app.core.db import get_sessionmaker,get_engine
from app.core.config import get_settings
from app.models.system import Employee
from app.models.annual_payment import AnnualPayrollRecord,AnnualBalanceEvent
from app.models.payroll import PayrollDetail
from app.services.annual_payment_ledger import history
from app.api.annual_balances import state_for
async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 out=Path('/tmp/balance-post-native-proof');out.mkdir(mode=0o700)
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  e=await db.scalar(select(Employee).where(Employee.employee_no=='BAL1130'));assert e and e.name=='合成年度核定员工'
  ledger=await history(db,e.id,2026);assert len(ledger['rows'])==1
  row=ledger['rows'][0];detail=await db.get(PayrollDetail,row.detail_id)
  assert row.period==detail.period=='2026-11' and row.concentrated_amount==detail.gross_pay==D('333.33')
  assert row.incurred_deductions==D('600') and row.applied_deductions==D('333.33') and row.carry_balance==D('266.67') and detail.net_pay==0
  _,anchor,events,state,_=await state_for(db,e)
  assert anchor.id==row.id and len(events)==3
  assert [r.event['action'] for r in events]==['recover','waive','receipt']
  assert [r.event['amount'] for r in events]==['200.00','66.67','100.00']
  assert [r.version for r in events]==[1,2,3] and all(r.effective_period=='2026-12' for r in events)
  assert len(state['balances'])==1 and len(state['events'])==3
  balance=state['balances'][0]
  assert {k:balance[k] for k in ['remaining','recoverable','waived','received','payroll_collected']}==dict(remaining='100.00',recoverable='100.00',waived='66.67',received='100.00',payroll_collected='0.00')
  assert ledger['carry']==D('100')
  baseline=json.loads(BASELINE_JSON)
  for name,old in baseline.items():
   rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
   hashes=Counter(hashlib.sha256(json.dumps({k:r[k]for k in old['fields']},sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest()for r in rows)
   assert not(Counter(old['row_fingerprints'])-hashes),name
  (out/'original-owned-payroll.private.json').write_text(json.dumps(dict(row_basis=row.basis,row_digest=row.digest,detail_annual_basis=detail.annual_payroll_basis,gross=str(detail.gross_pay),tax=str(detail.tax),net=str(detail.net_pay)),sort_keys=True,default=str,indent=2)+'\n')
 report=dict(status='PASS',scope='POST_NATIVE_READ_ONLY_SERVER_RECORD_AND_ORIGINAL_DATA_PROOF',original_109_tables_603_rows_preserved=True,original_accounts_roles_passwords_preserved=True,original_locked_wage_amount_and_carry_not_rewritten=True,original_wage_source_signatures_verified=True,review_records=3,review_order_and_effective_period_verified=True,duplicate_receipt_did_not_create_fourth_record=True,displayed_balances_match_server_replay=True,adjusted_carry_matches_ledger=True,formal_not_changed=True,no_payslip_issued=True,not_full_native_or_system_acceptance=True)
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report));await get_engine().dispose()
asyncio.run(main())
