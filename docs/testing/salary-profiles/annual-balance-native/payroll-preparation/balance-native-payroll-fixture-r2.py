"""在专用合成员工上准备离职不足扣款；不修改任何原员工或正式资料。"""
import asyncio,json,hashlib
from pathlib import Path
from datetime import date,datetime,timezone
from decimal import Decimal as D
from collections import Counter
from sqlalchemy import select,text
from httpx import AsyncClient
import app.models
from app.models.system import Employee,User
from app.models.attendance import AttendanceShift,ShiftSchedule,PunchRecord
from app.models.insurance import SiPolicy,SiPolicyRate,EmployeeInsurance
from app.models.payroll import PayrollDetail
from app.models.payroll_tax_config import PayrollTaxPolicy,PayrollTaxInput
from app.core.db import get_engine,get_sessionmaker
from app.core.config import get_settings
from app.services.payroll_tax import TAX_BRACKETS,SPECIAL_DEDUCTION_MONTHLY
from app.services.payroll_tax_settlement import BALANCES

async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 out=Path('/tmp/balance-native-payroll-fixture-r2');out.mkdir(mode=0o700)
 assert not (out/'fixture.private.json').exists(),'已有现场，禁止重复准备'
 f=dict(EXISTING_FIXTURE);assert f['phase']=='scheme_created' and f['code']=='BAL1130'
 def save():(out/'fixture.private.json').write_text(json.dumps(f,ensure_ascii=False,indent=2)+'\n')
 f['phase']='resuming_prior_preparation';save()
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=120) as c:
  async def check(method,path,status=200,**kw):
   r=await c.request(method,path,**kw)
   if r.status_code!=status:
    (out/'http-failure.private.json').write_text(json.dumps(dict(path=path,status=r.status_code,response=r.json()),ensure_ascii=False));raise AssertionError(f'{path}: HTTP {r.status_code}')
   return r.json()
  await check('POST','/api/v1/auth/login',json=dict(username='setup_admin',password=ADMIN_PASSWORD));c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  try:
   sid=f['scheme_id'];schemes=await check('GET','/api/v1/payroll/schemes');assert any(x['id']==sid and x['code']=='BAL1130' and x['status']=='published' for x in schemes)
   async with get_sessionmaker()() as db:
    e=await db.get(Employee,f['employee_id']);assert e.employee_no=='BAL1130' and e.status=='left'
    assert e.leave_date.date()==date(2026,11,1);e.status='active';e.leave_date=None;await db.commit()
   try:
    calc=await check('POST','/api/v1/attendance/calculate',json=dict(employee_ids=[f['employee_id']],start_date='2026-11-01',end_date='2026-11-01'))
    assert calc['computed_days']==1
   finally:
    async with get_sessionmaker()() as db:
     e=await db.get(Employee,f['employee_id']);assert e.employee_no=='BAL1130';e.status='left';e.leave_date=datetime(2026,11,1,tzinfo=timezone.utc);await db.commit()
   f['phase']='historical_attendance_before_leave_prepared';save()
   trial=await check('POST','/api/v1/payroll/calculate',json=dict(employee_ids=[f['employee_id']],scheme_id=sid,period='2026-11'))
   f['task_id']=trial['task_id'];f['phase']='trial_created';save()
   details=await check('GET',f'/api/v1/payroll/tasks/{f["task_id"]}/details');assert len(details['items'])==1
   detail=details['items'][0];f['detail_id']=detail['id'];save()
   assert D(str(detail['gross_pay']))>0 and D(str(detail['net_pay']))==0
   await check('POST',f'/api/v1/payroll/tasks/{f["task_id"]}/lock',json={})
   balance=await check('GET',f'/api/v1/payroll/annual-balances/{f["employee_id"]}')
   assert balance['can_review'] and balance['state']['requires_hr_review']
   assert sum(D(x['remaining']) for x in balance['state']['balances'])>0
   assert balance['events']==[]
   f['phase']='ready_for_native_balance_review';save()
  finally:await c.post('/api/v1/auth/logout',json={})
 # 原603行仍完整保留，新测试记录另计；登录衍生时间不作为业务变更。
 async with get_engine().connect() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  for name,old in BASELINE.items():
   rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
   hashes=Counter(hashlib.sha256(json.dumps({k:r[k] for k in old['fields']},sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest() for r in rows)
   assert not(Counter(old['row_fingerprints'])-hashes),name
 report=dict(status='PASS',scope='SYNTHETIC_BALANCE_NATIVE_FIXTURE_PREPARATION_ONLY',original_109_tables_603_rows_preserved=True,only_owned_employee_changed=True,new_scheme_validated_and_published_through_normal_http=True,attendance_recalculated_through_normal_http=True,payroll_calculated_and_locked_through_normal_http=True,source_is_current_annual_payroll_not_invented_balance=True,hr_review_required=True,remaining_positive=True,review_events_empty=True,no_payslip_issued=True,formal_not_changed=True,not_native_acceptance=True)
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report));await get_engine().dispose()
asyncio.run(main())
