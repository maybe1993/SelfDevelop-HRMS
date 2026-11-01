import asyncio,json,os
from datetime import date
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.attendance import AttendanceShift,DailyAttendance,LeaveRecord,LeaveUsage
from app.services.attendance_freshness import status
from app.services.leave_usage import calculate
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
async def main():
 async with get_sessionmaker()() as db:
  stage=os.environ['CHECK_STAGE']
  night=(await db.execute(select(AttendanceShift).where(AttendanceShift.code=='SHIFT-SAFARI'))).scalar_one_or_none()
  if stage=='invalid':
   assert night is None and (await db.execute(select(func.count(AttendanceShift.id)))).scalar_one()==2
   print(json.dumps({'status':'PASS','stage':stage,'invalid_shift_not_saved':True}));return
  assert night and night.id==3 and night.standard_minutes==480 and night.end_minute==1860 and night.end_day_offset==1
  daily=(await db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==2,DailyAttendance.work_date==date(2026,10,31)))).scalar_one()
  _,pending=await status(db,[1,2],date(2026,10,1),date(2026,10,31))
  if stage=='created':assert not pending and daily.actual_minutes==0
  elif stage in ('prepared','recalculated'):
   calc,_=await calculate(db,2,{'leave_type':'shift-demo','start_date':'2026-10-31','end_date':'2026-11-01','start_time':'22:00','end_time':'07:00'})
   assert calc['minutes']==480 and calc['days']=='1.000000'
   if stage=='prepared':assert len(pending)==1 and daily.actual_minutes==0
   else:assert not pending and daily.actual_minutes==daily.standard_minutes==480 and daily.late_minutes==daily.early_leave_minutes==0
  else:raise ValueError('unknown stage')
  assert (await db.execute(select(func.count(LeaveRecord.id)))).scalar_one()==0
  assert (await db.execute(select(func.count(LeaveUsage.id)))).scalar_one()==0
  print(json.dumps({'status':'PASS','stage':stage,'night_standard_minutes':night.standard_minutes,'daily_standard_minutes':daily.standard_minutes,'daily_actual_minutes':daily.actual_minutes,'pending_count':len(pending),'quota_checked_without_creating_leave':stage in ('prepared','recalculated')},ensure_ascii=False))
asyncio.run(main())
