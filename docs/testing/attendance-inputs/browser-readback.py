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
  from app.models.attendance import AttendanceMonthSummary
  from app.services.attendance_inputs import month_status
  months=(await db.execute(select(AttendanceMonthSummary).order_by(AttendanceMonthSummary.employee_id))).scalars().all()
  assert len(months)==2
  msg=await month_status(db,months[1],date(2026,10,1),date(2026,10,31))
  stage=os.environ['CHECK_STAGE'];fresh=await detail_status(db,details[1],date(2026,10,1),date(2026,10,31))
  assert task.status=='calculated' and not changes
  if stage=='baseline':assert task.total_net==2000 and not pending and not fresh and not msg and row.actual_minutes==0
  elif stage=='imported':assert task.total_net==2000 and len(pending)==1 and row.actual_minutes==0 and fresh and msg and months[1].actual_days==0
  elif stage=='recalculated':assert task.total_net==2000 and not pending and row.actual_minutes==480 and fresh and msg and months[1].actual_days==0
  elif stage=='refreshed':assert task.total_net==2000 and not pending and row.actual_minutes==480 and fresh and not msg and months[1].actual_days==1
  elif stage=='retrial':assert task.total_net==2480 and not pending and not fresh and not msg and months[1].actual_days==1
  else:raise ValueError('unknown stage')
  print(json.dumps({'status':'PASS','stage':stage,'task_status':task.status,'total_net':str(task.total_net),'actual_minutes':row.actual_minutes,'pending_count':len(pending),'month_needs_refresh':bool(msg),'month_actual_days':str(months[1].actual_days),'draft_reference_matches':not bool(fresh)},ensure_ascii=False))
asyncio.run(main())
