import asyncio,json,os
from decimal import Decimal
from sqlalchemy import select,func
from app.core.db import get_sessionmaker
from app.core.config import get_settings
assert get_settings().DATABASE_URL.endswith("/request_contract_demo")
from app.models.attendance import DailyAttendance, AttendanceChange, LeaveRecord
from app.models.payroll import PayrollTask, PayrollDetail, TaxLedger
from app.services.attendance_freshness import status,detail_status
from datetime import date
async def main():
 async with get_sessionmaker()() as db:
  task=(await db.execute(select(PayrollTask))).scalar_one()
  details=(await db.execute(select(PayrollDetail).order_by(PayrollDetail.employee_id))).scalars().all()
  assert len(details)==2
  row=(await db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==2,DailyAttendance.work_date==date(2026,10,31)))).scalar_one()
  assert (await db.execute(select(func.count(DailyAttendance.id)))).scalar_one()==62
  changes=(await db.execute(select(AttendanceChange).order_by(AttendanceChange.id))).scalars().all()
  _,pending=await status(db,[1,2],date(2026,10,1),date(2026,10,31))
  stage=os.environ['CHECK_STAGE'];fresh=await detail_status(db,details[1],date(2026,10,1),date(2026,10,31))
  if stage=='baseline':assert task.status=='calculated' and task.total_net==2000 and not changes and not pending and not fresh
  if stage=='approved':assert task.status=='calculated' and task.total_net==2000 and len(changes)==1 and len(pending)==1 and row.leave_minutes==0 and fresh
  if stage=='recalculated':assert task.status=='calculated' and task.total_net==2000 and not pending and row.leave_minutes==480 and fresh
  if stage=='retrial':assert task.status=='calculated' and task.total_net==1520 and not pending and not fresh
  if stage in ('locked','locked_after_cancel','frozen'):
   assert task.status=='locked' and task.total_net==1520 and all(d.status=='locked' for d in details)
   ledgers=(await db.execute(select(TaxLedger))).scalars().all();assert len(ledgers)==2 and all(l.months_paid==10 and l.version==1 for l in ledgers)
   assert sum(l.cumulative_income for l in ledgers)==1520
  if stage=='locked':assert not pending and not fresh and row.leave_minutes==480
  if stage=='locked_after_cancel':assert len(pending)==1 and row.leave_minutes==480 and len(changes)==2 and fresh
  if stage=='frozen':assert not pending and row.leave_minutes==0 and len(changes)==2 and fresh
  print(json.dumps({'status':'PASS','stage':stage,'task_status':task.status,'total_net':str(task.total_net),'daily_count':62,'leave_minutes':row.leave_minutes,'pending_count':len(pending),'change_count':len(changes),'draft_reference_matches':not bool(fresh),'locked_amount_unchanged':stage=='frozen'},ensure_ascii=False))
asyncio.run(main())
