import asyncio,json,os
from datetime import date
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.attendance import DailyAttendance,AttendanceSpecial,AttendanceChange
from app.models.approval import FlowInstance,OvertimeApprovalEffect
from app.models.rule_version import AttendanceRuleVersion,OvertimeExecutionEvent
from app.services.attendance_freshness import status
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
async def main():
 async with get_sessionmaker()() as db:
  stage=os.environ['CHECK_STAGE'];day=date(2026,11,3)
  d=(await db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==1,DailyAttendance.work_date==day))).scalar_one()
  versions=(await db.execute(select(func.count(AttendanceRuleVersion.id)))).scalar_one()
  events=(await db.execute(select(func.count(OvertimeExecutionEvent.id)))).scalar_one()
  receipts=(await db.execute(select(OvertimeApprovalEffect))).scalars().all()
  specials=(await db.execute(select(AttendanceSpecial))).scalars().all()
  instances=(await db.execute(select(FlowInstance))).scalars().all()
  changes=(await db.execute(select(func.count(AttendanceChange.id)))).scalar_one()
  _,pending=await status(db,[1],day,day)
  expected={'baseline':(0,0,0,0,0,77,0),'submitted':(0,0,0,0,0,77,0),'approved':(0,0,1,1,1,77,1),'saved':(1,0,1,1,1,77,1),'enabled':(1,1,1,1,1,77,1),'calculated':(1,1,1,1,1,60,0),'cancelled':(1,1,1,1,2,60,1),'cleared':(1,1,1,1,2,0,0)}[stage]
  actual=(versions,events,len(receipts),len(specials),changes,d.workday_ot_minutes,len(pending));assert actual==expected,(stage,actual,expected)
  if stage=='submitted':assert len(instances)==1 and instances[0].status=='pending'
  if stage not in ('baseline','submitted'):assert len(instances)==1 and instances[0].status=='approved'
  if stage in ('calculated','cancelled','cleared'):
   b=d.overtime_basis;assert b['policy']=='approved-interval-v1' and b['version_id']==1 and b['event_id']==1 and len(b['source_records'])==1
   assert b['raw_minutes']==(0 if stage=='cleared' else 77) and b['effective_minutes']==d.workday_ot_minutes
   assert b['accepted_intervals']==([] if stage=='cleared' else [[1080,1157]])
  else:assert d.overtime_basis is None
  if stage in ('cancelled','cleared'):assert specials[0].status=='cancelled' and receipts[0].cancel_reason=='演示取消，不再安排'
  print(json.dumps({'status':'PASS','stage':stage,'version_count':versions,'event_count':events,'receipt_count':len(receipts),'special_count':len(specials),'change_count':changes,'effective_minutes':d.workday_ot_minutes,'pending_count':len(pending),'rule_version':d.rule_version,'overtime_basis':d.overtime_basis},ensure_ascii=False))
asyncio.run(main())
