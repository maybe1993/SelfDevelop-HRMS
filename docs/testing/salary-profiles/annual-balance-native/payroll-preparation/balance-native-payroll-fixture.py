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
 out=Path('/tmp/balance-native-payroll-fixture');out.mkdir(mode=0o700)
 assert not (out/'fixture.private.json').exists(),'已有现场，禁止重复准备'
 f=dict(code='BAL1130',phase='starting')
 def save():(out/'fixture.private.json').write_text(json.dumps(f,ensure_ascii=False,indent=2)+'\n')
 save()
 async with get_sessionmaker()() as db:
  e=await db.scalar(select(Employee).where(Employee.employee_no==f['code']));assert e and e.name=='合成年度核定员工'
  f['employee_id']=e.id
  assert not await db.scalar(select(EmployeeInsurance.id).where(EmployeeInsurance.employee_id==e.id))
  assert not await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id==e.id))
  actor=await db.scalar(select(User.id).where(User.username=='setup_admin'));assert actor
  shift=AttendanceShift(code='BAL1130',name='合成核定八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active')
  policy=SiPolicy(code='BAL1130',name='合成核定参保政策',effective_from=date(2026,11,1),status='active')
  db.add_all([shift,policy]);await db.flush();f.update(shift_id=shift.id,policy_id=policy.id)
  for kind in ['pension','medical','unemployment','work_injury','maternity','housing']:
   db.add(SiPolicyRate(policy_id=policy.id,kind=kind,employee_rate=D('.01'),employer_rate=D('.01'),base_floor=D('1000'),base_ceiling=D('30000')))
  db.add(EmployeeInsurance(employee_id=e.id,policy_id=policy.id,effective_from=date(2026,11,1),declared_base=D('10000'),base_year=2026,status='active',remark='仅为隔离实操构造不足扣款，不用于公司政策'))
  day=date(2026,11,1);db.add(ShiftSchedule(employee_id=e.id,work_date=day,shift_id=shift.id))
  for side,minute in [('punch_in',540),('punch_out',1080)]:db.add(PunchRecord(employee_id=e.id,work_date=day,punch_type=side,punch_minute=minute,source_system='csv',external_id=f'BAL1130-{day}-{side}',content_hash=hashlib.sha256(f'BAL1130-{day}-{side}-{minute}'.encode()).hexdigest()))
  tax=PayrollTaxPolicy(name='合成核定累计预扣政策',effective_from=date(2020,1,1),source='仅隔离实操配置，不用于正式计税',created_by=actor,parameters=dict(monthly_threshold='5000',brackets=[dict(lower=str(x.lower),upper=str(x.upper) if x.upper is not None else None,rate=str(x.rate),quick_deduction=str(x.quick_deduction)) for x in TAX_BRACKETS]))
  db.add(tax);await db.flush();f['tax_policy_id']=tax.id
  db.add(PayrollTaxInput(employee_id=e.id,period='2026-11',version=1,policy_id=tax.id,created_by=actor,reason='隔离实操明确核对期初为0',parameters=dict(tax_method='resident_cumulative',special_additional={k:'0' for k in SPECIAL_DEDUCTION_MONTHLY},other_deduction='0',opening={**{k:'0' for k in BALANCES},'months_paid':0})))
  # 专用员工只任职一天，离职结清金额小于当月个人缴费，用于真实核定剩余款。
  e.status='left';e.leave_date=datetime(2026,11,1,tzinfo=timezone.utc)
  await db.commit();f['phase']='own_seed_committed';save()
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=120) as c:
  async def check(method,path,status=200,**kw):
   r=await c.request(method,path,**kw)
   if r.status_code!=status:
    (out/'http-failure.private.json').write_text(json.dumps(dict(path=path,status=r.status_code,response=r.json()),ensure_ascii=False));raise AssertionError(f'{path}: HTTP {r.status_code}')
   return r.json()
  await check('POST','/api/v1/auth/login',json=dict(username='setup_admin',password=ADMIN_PASSWORD));c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  try:
   scheme=await check('POST','/api/v1/payroll/schemes',201,json=dict(code='BAL1130',name='合成离职待扣款核对方案',effective_from='2026-11-01',description='仅为隔离实操，不影响原员工'))
   sid=scheme['id'];f['scheme_id']=sid;f['phase']='scheme_created';save()
   for code,name,formula,kind,order in [('BASE','日常应发','base_salary * attendance_factor','income',0),('ANN','年度集中发放','annual_payment','income',10),('SIHF','个人社保公积金','si_employee + hf_employee','deduction',20),('PRIOR','以前待扣款本期扣回','annual_prior_repayment','deduction',30)]:
    await check('POST',f'/api/v1/payroll/schemes/{sid}/items',201,json=dict(code=code,name=name,formula=formula,item_type=kind,calc_order=order))
   await check('POST',f'/api/v1/payroll/schemes/{sid}/validate',json={});await check('POST',f'/api/v1/payroll/schemes/{sid}/publish',json={})
   await check('POST','/api/v1/attendance/calculate',json=dict(employee_ids=[f['employee_id']],start_date='2026-11-01',end_date='2026-11-30'))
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
