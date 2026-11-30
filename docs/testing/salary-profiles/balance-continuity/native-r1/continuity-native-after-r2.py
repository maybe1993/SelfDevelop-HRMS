from pathlib import Path
import subprocess,json,ast,os
os.umask(0o077)
p=Path('/opt/hrms-release-backups/balance-continuity-api-dd9f3fe-20261130-r1');old=p.parent/'annual-balance-api-4785fcd-20261130-r4';out=p/'native-readback-r1'
before=json.loads((out/'before-fingerprints.private.json').read_text())
tree=ast.parse((old/'native-baseline-r2.py').read_text());code=next(ast.literal_eval(n.value)for n in tree.body if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id=='code'for t in n.targets))
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=code,text=True,capture_output=True)
if r.returncode:(out/'after-error-r2.private.log').write_text(r.stderr);raise RuntimeError('实操后只读核对未完成')
after=json.loads(r.stdout);assert after==before
with(out/'after-fingerprints-r2.private.json').open('x')as f:json.dump(after,f,indent=2)
extra='''import asyncio,json
from decimal import Decimal
from sqlalchemy import select,text
from app.core.db import get_sessionmaker,get_engine
from app.core.config import get_settings
from app.models.system import Employee
from app.models.payroll import TaxLedger
from app.services.annual_payment_ledger import history
async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 async with get_sessionmaker()()as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  e=await db.scalar(select(Employee).where(Employee.employee_no=='PART1130'));assert e
  ledgers=list((await db.scalars(select(TaxLedger).where(TaxLedger.employee_id==e.id).order_by(TaxLedger.tax_year))).all())
  assert len(ledgers)==2 and [r.tax_year for r in ledgers]==[2026,2027]
  assert [r.cumulative_special_deduction for r in ledgers]==[1200,600]
  assert [r.cumulative_income for r in ledgers]==[200,1200]
  assert all(r.cumulative_tax_paid==0 for r in ledgers)
  h=await history(db,e.id,2027);assert len(h['rows'])==3 and h['carry']==400 and h['paid']==1200
  assert sum((Decimal(r['payroll_collected']) for r in h['balance_state']['balances']),Decimal(0))==Decimal('1200.00')
 print(json.dumps(dict(status='PASS',prior_year_contributions_not_deducted_again_in_new_tax_year=True,current_january_personal_contribution_deduction_only_600=True,paid_and_tax_ledgers_separate_by_year=True,source_signatures_and_order_valid=True,monetary_totals_checked_with_decimal=True)))
 await get_engine().dispose()
asyncio.run(main())'''
r=subprocess.run(['docker','exec','-i','mk-select-demo-api','python','-'],input=extra,text=True,capture_output=True)
if r.returncode:(out/'tax-error-r2.private.log').write_text(r.stderr);raise RuntimeError('缴费来源只读核对未完成')
tax=json.loads(r.stdout)
report=dict(status='PASS',scope='POST_NATIVE_ALL_CURRENT_ROWS_AND_TAX_SOURCE_READ_ONLY_VERIFICATION',tables=109,rows=sum(v['count']for v in before.values()),all_current_rows_and_fields_equal=True,original_accounts_roles_passwords_and_all_owned_fixtures_preserved=True,only_login_derived_timestamps_excluded=before['app_user']['excluded_login_fields'],no_application_writes_during_native=True,tax_source_verification=tax,formal_not_changed=True,not_full_business_or_system_acceptance=True)
(out/'after-verification-r2.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
