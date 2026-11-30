"""同一原工资样本回读及跨年扣回；原工资完整字段保留。"""
import asyncio,json,hashlib
from pathlib import Path
from decimal import Decimal as D
from collections import Counter
from sqlalchemy import text,select
from httpx import AsyncClient
from app.core.db import get_engine,get_sessionmaker
from app.core.config import get_settings
from app.models.payroll import PayrollDetail
from app.services.annual_payment_ledger import history

async def snap():
 result={}
 async with get_engine().connect()as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  for name,old in BASELINE.items():
   rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
   hashes=Counter(hashlib.sha256(json.dumps({k:r[k]for k in old['fields']},sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest()for r in rows)
   result[name]=dict(count=len(rows),row_fingerprints=dict(hashes))
 return result

async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 out=Path('/tmp/partial-native-live-after');out.mkdir(mode=0o700)
 assert not(out/'fixture.private.json').exists(),'已有现场，不重复执行'
 f=dict(EXISTING_FIXTURE);assert f['code']=='PART1130' and f['phase']=='ready_for_fixed_readback_and_january'
 def save():(out/'fixture.private.json').write_text(json.dumps(f,ensure_ascii=False,indent=2)+'\n')
 before=await snap();eid=f['employee_id'];save();base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=120)as c:
  async def check(method,path,status=200,**kw):
   r=await c.request(method,path,**kw)
   if r.status_code!=status:
    (out/'http-failure.private.json').write_text(json.dumps(dict(path=path,status=r.status_code,response=r.json()),ensure_ascii=False));raise AssertionError(f'{path}: HTTP {r.status_code}')
   return r.json()
  await check('POST','/api/v1/auth/login',json=dict(username='setup_admin',password=ADMIN_PASSWORD));c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  try:
   fixed=await check('GET',f'/api/v1/payroll/annual-balances/{eid}')
   assert not fixed['can_review'] and fixed['events']==[]
   assert sum(D(r['remaining'])for r in fixed['state']['balances'])==1000
   assert sum(D(r['payroll_collected'])for r in fixed['state']['balances'])==200
   assert len(fixed['state']['balances'])==4 and any(r['remaining']=='0.00' and r['payroll_collected']=='100.00'for r in fixed['state']['balances'])
   f['phase']='old_two_month_counter_readback_corrected';save()
   calc=await check('POST','/api/v1/payroll/calculate',json=dict(employee_ids=[eid],scheme_id=f['scheme_id'],period='2027-01'))
   tid=calc['task_id'];f['tasks']['2027-01']=tid;save()
   page=await check('GET',f'/api/v1/payroll/tasks/{tid}/details');assert len(page['items'])==1
   detail=page['items'][0];f['details']['2027-01']=detail['id'];save()
   assert D(str(detail['gross_pay']))==1200 and D(str(detail['net_pay']))==0
   async with get_sessionmaker()()as db:
    row=await db.get(PayrollDetail,detail['id']);basis=row.annual_payroll_basis
    assert D(basis['prior_carry'])==1000 and D(basis['settlement']['applied'])==1200 and D(basis['settlement']['carry'])==400
   await check('POST',f'/api/v1/payroll/tasks/{tid}/lock',json={})
   afterread=await check('GET',f'/api/v1/payroll/annual-balances/{eid}')
   assert sum(D(r['remaining'])for r in afterread['state']['balances'])==400
   assert sum(D(r['payroll_collected'])for r in afterread['state']['balances'])==1200
   assert len(afterread['state']['balances'])==5
   assert sum(r['remaining']=='0.00'for r in afterread['state']['balances'])==4
   assert not afterread['can_review'] and afterread['events']==[]
   # 重复锁定不重复结转或再次扣回。
   assert (await check('POST',f'/api/v1/payroll/tasks/{tid}/lock',json={}))['idempotent']
   again=await check('GET',f'/api/v1/payroll/annual-balances/{eid}');assert again==afterread
   f['phase']='cross_year_locked_ready_for_native_readback';save()
  finally:await c.post('/api/v1/auth/logout',json={})
 async with get_sessionmaker()()as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  for period,oldrow in LOCKED_DETAILS.items():
   row=(await db.execute(text('SELECT to_jsonb(t) FROM payroll_detail t WHERE id=:id'),dict(id=oldrow['id']))).scalar_one()
   assert row==oldrow,period
  state2026=await history(db,eid,2026);state2027=await history(db,eid,2027)
  assert state2026['paid']==200 and state2027['paid']==1200 and state2026['carry']==state2027['carry']==400
 after=await snap()
 for name in before:
  assert not(Counter(before[name]['row_fingerprints'])-Counter(after[name]['row_fingerprints'])),name
  assert not(Counter(BASELINE[name]['row_fingerprints'])-Counter(after[name]['row_fingerprints'])),name
 report=dict(status='PASS',scope='LIVE_SYNTHETIC_NORMAL_PAYROLL_PARTIAL_AND_CROSS_YEAR_HTTP',same_pre_fix_two_locked_wages_read_back=True,old_200_collection_display_corrected_without_rewriting_wages=True,january_gross='1200.00',january_prior_carry='1000.00',january_current_and_prior_applied='1200.00',january_carry='400.00',deferred_collections_cumulative='1200.00',fully_cleared_source_rows_retained=4,new_current_direct_deduction_not_miscounted_as_later_collection=True,repeat_lock_once=True,yearly_paid_separate_and_carry_continuous=True,all_fields_of_old_two_locked_details_preserved=True,original_109_tables_603_rows_and_prior_native_fixture_preserved=True,no_payslip_issued=True,formal_not_changed=True,not_full_business_or_native_acceptance=True)
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report));await get_engine().dispose()
asyncio.run(main())
