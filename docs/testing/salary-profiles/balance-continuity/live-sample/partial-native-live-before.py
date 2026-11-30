"""服务器专用低额年度工资样本，正常接口形成分次扣回；非公司工资方案验收。"""
import asyncio,json,hashlib,calendar
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal as D
from collections import Counter
from sqlalchemy import select,text
from httpx import AsyncClient
import app.models
from app.core.db import get_engine,get_sessionmaker
from app.core.config import get_settings
from app.models.system import Employee,User
from app.models.attendance import AttendanceShift,ShiftSchedule,PunchRecord
from app.models.insurance import SiPolicy,SiPolicyRate,EmployeeInsurance
from app.models.payroll import PayrollDetail
from app.models.payroll_tax_config import PayrollTaxPolicy,PayrollTaxInput
from app.services.payroll_tax import TAX_BRACKETS,SPECIAL_DEDUCTION_MONTHLY
from app.services.payroll_tax_settlement import BALANCES

async def snapshot():
 result={}
 async with get_engine().connect()as db:
  await db.execute(text('SET TRANSACTION READ ONLY'));await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
  for name,baseline in BASELINE.items():
   rows=list((await db.execute(text(f'SELECT to_jsonb(t) FROM "{name}" t'))).scalars())
   hashes=Counter(hashlib.sha256(json.dumps({k:r[k]for k in baseline['fields']},sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest()for r in rows)
   result[name]=dict(fields=baseline['fields'],count=len(rows),row_fingerprints=dict(hashes))
 return result

async def main():
 assert get_settings().DATABASE_URL.rsplit('/',1)[-1]=='mk_select_demo'
 out=Path('/tmp/partial-native-live-before');out.mkdir(mode=0o700)
 assert not(out/'fixture.private.json').exists(),'已有准备现场，不重复创建'
 f=dict(code='PART1130',name='合成分次跨年工资员工',phase='starting')
 def save():(out/'fixture.private.json').write_text(json.dumps(f,ensure_ascii=False,indent=2)+'\n')
 before=await snapshot();assert len(before)==109
 (out/'before-fingerprints.private.json').write_text(json.dumps(before,indent=2)+'\n');save()
 async with get_sessionmaker()()as db:assert not await db.scalar(select(Employee.id).where(Employee.employee_no==f['code']))
 base='http://api:8000'
 async with AsyncClient(base_url=base,headers={'Origin':base},timeout=120)as c:
  async def check(method,path,status=200,**kwargs):
   r=await c.request(method,path,**kwargs)
   if r.status_code!=status:
    (out/'http-failure.private.json').write_text(json.dumps(dict(path=path,status=r.status_code,response=r.json()),ensure_ascii=False));raise AssertionError(f'{path}: HTTP {r.status_code}')
   return r.json()
  await check('POST','/api/v1/auth/login',json=dict(username='setup_admin',password=ADMIN_PASSWORD));c.headers['X-CSRF-Token']=c.cookies['csrf_token']
  try:
   person=await check('POST','/api/v1/hr/employees',201,json=dict(employee_no=f['code'],name=f['name'],hire_date='2026-11-01'))
   eid=person['id'];f['employee_id']=eid;f['phase']='employee_created';save()
   profile=await check('GET',f'/api/v1/hr/employees/{eid}/salary-profiles');assert profile['items']==[]
   await check('PUT',f'/api/v1/hr/employees/{eid}/salary-profile',json=dict(expected_configuration_token=profile['configuration_token'],effective_from='2026-11-01',monthly_salary=None,annual_salary='1200.00',annual_payout_mode='quarterly',monthly_payout_ratio='0'))
   for year,month in [(2026,12),(2027,1)]:
    path=f'/api/v1/hr/employees/{eid}/annual-payment-plans?year={year}';old=await check('GET',path);assert old['items']==[]
    await check('POST',path,201,json=dict(expected_configuration_token=old['configuration_token'],month_ratios=[dict(month=month,ratio='1')],reason='仅为隔离样本构造分次扣回与跨年，不用于公司工资标准',opening_balance=None))
   async with get_sessionmaker()()as db:
    actor=await db.scalar(select(User.id).where(User.username=='setup_admin'));assert actor
    shift=AttendanceShift(code=f['code'],name='合成分次八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active')
    policy=SiPolicy(code=f['code'],name='合成分次缴费政策',effective_from=date(2026,11,1),status='active');db.add_all([shift,policy]);await db.flush()
    f.update(shift_id=shift.id,policy_id=policy.id)
    for kind in ['pension','medical','unemployment','work_injury','maternity','housing']:
     db.add(SiPolicyRate(policy_id=policy.id,kind=kind,employee_rate=D('.01'),employer_rate=D('.01'),base_floor=D('1000'),base_ceiling=D('30000')))
    db.add(EmployeeInsurance(employee_id=eid,policy_id=policy.id,effective_from=date(2026,11,1),declared_base=D('10000'),base_year=2026,status='active',remark='仅隔离合成样本，不用于正式参保'))
    tax=PayrollTaxPolicy(name='合成分次累计预扣政策',effective_from=date(2020,1,1),source='仅隔离样本，不用于公司计税',created_by=actor,parameters=dict(monthly_threshold='5000',brackets=[dict(lower=str(x.lower),upper=str(x.upper)if x.upper is not None else None,rate=str(x.rate),quick_deduction=str(x.quick_deduction))for x in TAX_BRACKETS]));db.add(tax);await db.flush();f['tax_policy_id']=tax.id
    for period in ['2026-11','2026-12','2027-01']:
     year,month=map(int,period.split('-'))
     db.add(PayrollTaxInput(employee_id=eid,period=period,version=1,policy_id=tax.id,created_by=actor,reason='隔离样本核对期初为0',parameters=dict(tax_method='resident_cumulative',special_additional={k:'0'for k in SPECIAL_DEDUCTION_MONTHLY},other_deduction='0',opening={**{k:'0'for k in BALANCES},'months_paid':0})))
     for dayno in range(1,calendar.monthrange(year,month)[1]+1):
      day=date(year,month,dayno);db.add(ShiftSchedule(employee_id=eid,work_date=day,shift_id=shift.id))
      for side,minute in [('punch_in',540),('punch_out',1080)]:db.add(PunchRecord(employee_id=eid,work_date=day,punch_type=side,punch_minute=minute,source_system='csv',external_id=f'{f["code"]}-{day}-{side}',content_hash=hashlib.sha256(f'{f["code"]}-{day}-{side}-{minute}'.encode()).hexdigest()))
    await db.commit();f['phase']='owned_calendar_insurance_tax_seeded';save()
   scheme=await check('POST','/api/v1/payroll/schemes',201,json=dict(code=f['code'],name='合成分次跨年工资方案',effective_from='2026-11-01',description='只用于验证结转，非公司工资标准'))
   sid=scheme['id'];f['scheme_id']=sid;save()
   for code,name,formula,kind,order in [('BASE','日常应发','base_salary * attendance_factor','income',0),('ANN','年度集中发放','annual_payment','income',10),('SIHF','个人社保公积金','si_employee + hf_employee','deduction',20),('PRIOR','以前待扣款本期扣回','annual_prior_repayment','deduction',30)]:
    await check('POST',f'/api/v1/payroll/schemes/{sid}/items',201,json=dict(code=code,name=name,formula=formula,item_type=kind,calc_order=order))
   await check('POST',f'/api/v1/payroll/schemes/{sid}/validate',json={});await check('POST',f'/api/v1/payroll/schemes/{sid}/publish',json={})
   await check('POST','/api/v1/attendance/calculate',json=dict(employee_ids=[eid],start_date='2026-11-01',end_date='2027-01-31'))
   f['tasks']={};f['details']={};f['phase']='inputs_ready';save()
   for period,expected_gross,expected_carry in [('2026-11','0.00','600.00'),('2026-12','200.00','1000.00')]:
    calc=await check('POST','/api/v1/payroll/calculate',json=dict(employee_ids=[eid],scheme_id=sid,period=period));tid=calc['task_id'];f['tasks'][period]=tid;save()
    page=await check('GET',f'/api/v1/payroll/tasks/{tid}/details');assert len(page['items'])==1
    detail=page['items'][0];f['details'][period]=detail['id'];save()
    assert D(str(detail['gross_pay']))==D(expected_gross) and D(str(detail['net_pay']))==0
    await check('POST',f'/api/v1/payroll/tasks/{tid}/lock',json={})
    async with get_sessionmaker()()as db:
     row=await db.get(PayrollDetail,detail['id']);assert row.annual_payroll_basis['settlement']['carry']==expected_carry
    f['phase']=period+'_locked';save()
   readback=await check('GET',f'/api/v1/payroll/annual-balances/{eid}')
   assert not readback['can_review'] and readback['events']==[]
   assert sum(D(r['remaining'])for r in readback['state']['balances'])==1000
   # 原镜像余额正确，但已在十二月工资扣回200，页面累计仍显示0。
   assert sum(D(r['payroll_collected'])for r in readback['state']['balances'])==0
   f['phase']='ready_for_fixed_readback_and_january';save()
  finally:await c.post('/api/v1/auth/logout',json={})
 after=await snapshot()
 for n in before:
  assert not(Counter(before[n]['row_fingerprints'])-Counter(after[n]['row_fingerprints'])),n
  assert not(Counter(BASELINE[n]['row_fingerprints'])-Counter(after[n]['row_fingerprints'])),n
 # 保存新工资的全部原字段，后续试算/扣回不能重写。
 async with get_sessionmaker()()as db:
  rows={}
  for period,detailid in f['details'].items():
   row=(await db.execute(text('SELECT to_jsonb(t) FROM payroll_detail t WHERE id=:id'),dict(id=detailid))).scalar_one();rows[period]=row
  (out/'locked-details.private.json').write_text(json.dumps(rows,sort_keys=True,default=str,indent=2)+'\n')
 report=dict(status='PASS',scope='LIVE_SYNTHETIC_NORMAL_PAYROLL_PARTIAL_SAMPLE_PREPARATION_ONLY',original_109_tables_603_rows_and_prior_native_fixture_preserved=True,new_employee=1,no_new_account_or_role=True,normal_salary_plan_and_scheme_apis=True,normal_attendance_and_payroll_apis=True,locked_periods=['2026-11','2026-12'],gross_each_period=['0.00','200.00'],carry_each_period=['600.00','1000.00'],old_counter_display_zero_despite_200_collected_reproduced=True,january_inputs_prepared_not_calculated=True,formal_not_changed=True,no_payslip_issued=True,not_application_fix_or_full_business_acceptance=True)
 (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report));await get_engine().dispose()
asyncio.run(main())
