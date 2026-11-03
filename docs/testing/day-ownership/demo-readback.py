import asyncio,json,os
from datetime import date
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.attendance import DailyAttendance,AttendanceSpecial,AttendanceChange
from app.models.approval import FlowInstance,OvertimeApprovalEffect
from app.models.rule_version import AttendanceRuleVersion,OvertimeExecutionEvent
from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
from app.services.attendance_freshness import status
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
async def main():
 async with get_sessionmaker()() as db:
  stage=os.environ['CHECK_STAGE'];day=date(2026,11,3)
  d=(await db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==1,DailyAttendance.work_date==day))).scalar_one()
  tail=(await db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==1,DailyAttendance.work_date==date(2026,11,4)))).scalar_one()
  counts={cls.__tablename__:(await db.execute(select(func.count()).select_from(cls))).scalar_one() for cls in [AttendanceRuleVersion,OvertimeExecutionEvent,OvertimeApprovalEffect,AttendanceSpecial,AttendanceChange,AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent]}
  instances=(await db.execute(select(FlowInstance))).scalars().all()
  _,pending=await status(db,[1],day,day)
  rows=(await db.execute(select(AttendanceDayVersion))).scalars().all()
  expected={'baseline':480,'submitted':480,'approved':480,'saved':480,'enabled':480,'policies':480,'calculated':240,'stopped':240,'blocked':240,'restored':240,'cancelled':240,'cleared':0}[stage]
  assert d.workday_ot_minutes==expected,(stage,d.workday_ot_minutes,expected)
  assert tail.workday_ot_minutes+tail.restday_ot_minutes+tail.holiday_ot_minutes==0
  if stage in ['policies','calculated','stopped','blocked','restored','cancelled','cleared']:
   assert counts['attendance_day_plan']==2 and counts['attendance_day_version']==3
   assert counts['attendance_rule_version']==1 and counts['overtime_execution_event']==1 and counts['overtime_approval_effect']==1 and counts['attendance_special']==1
   assert counts['attendance_change']==(2 if stage in ['cancelled','cleared'] else 1)
   assert counts['attendance_day_event']==(2 if stage in ['policies','calculated'] else 3 if stage in ['stopped','blocked'] else 4)
   assert len(pending)==(0 if stage in ['calculated','cleared'] else 1)
  if stage=='baseline':assert not instances
  elif stage=='submitted':assert len(instances)==1 and instances[0].status=='pending'
  else:assert len(instances)==1 and instances[0].status=='approved'
  if stage in ['calculated','stopped','blocked','restored','cancelled','cleared']:
   assert d.overtime_basis['policy']=='approved-crossday-v1'
   assert d.overtime_basis['accepted_intervals']==([] if stage=='cleared' else [[1320,1560]])
   assert d.rule_version.startswith('otx:')
   assert d.overtime_basis['ownership']['policy_id']==2 and d.overtime_basis['ownership']['version_id']==3
   assert d.overtime_basis['ownership']['event_id']==(4 if stage=='cleared' else 2)
  print(json.dumps({'status':'PASS','stage':stage,'counts':counts,'effective_minutes':d.workday_ot_minutes,'tail_minutes':0,'pending_count':len(pending),'rule_version':d.rule_version,'calculated_at':str(d.calculated_at),'input_signature':d.input_signature,'overtime_basis':d.overtime_basis,'policies':[{'id':r.id,'plan_id':r.plan_id,'snapshot':r.snapshot,'digest':r.digest} for r in rows]},ensure_ascii=False))
asyncio.run(main())
