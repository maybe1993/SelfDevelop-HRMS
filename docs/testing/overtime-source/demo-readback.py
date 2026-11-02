import asyncio,json,os
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.approval import FlowInstance,OvertimeApprovalEffect
from app.models.attendance import AttendanceSpecial,AttendanceChange
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
async def main():
 async with get_sessionmaker()() as db:
  stage=os.environ['CHECK_STAGE'];inst=(await db.execute(select(FlowInstance))).scalar_one_or_none()
  rows=(await db.execute(select(AttendanceSpecial))).scalars().all();effects=(await db.execute(select(OvertimeApprovalEffect))).scalars().all()
  changes=(await db.execute(select(func.count(AttendanceChange.id)))).scalar_one()
  if stage=='baseline':assert inst is None and not rows and not effects and changes==0
  elif stage=='submitted':assert inst.status=='pending' and not rows and not effects and changes==0
  else:
   assert inst.status=='approved' and len(rows)==len(effects)==1
   r,e=rows[0],effects[0];assert r.approval_instance_id==inst.id and e.special_record_id==r.id and r.employee_id==1
   assert str(r.start_date)=='2026-11-03' and str(r.end_date)=='2026-11-03' and r.start_minute==1080 and r.end_minute==1200 and r.hours==2
   from app.services.overtime_completion import verify
   verify(e,r,inst)
   assert r.status==('cancelled' if stage=='cancelled' else 'approved') and changes==(2 if stage=='cancelled' else 1)
   if stage=='cancelled':assert e.cancel_reason=='演示取消，不再安排' and e.cancelled_by==1
  print(json.dumps({'status':'PASS','stage':stage,'instance_status':inst.status if inst else None,'special_count':len(rows),'receipt_count':len(effects),'change_count':changes,'business_status':rows[0].status if rows else None},ensure_ascii=False))
asyncio.run(main())
