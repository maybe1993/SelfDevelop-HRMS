import asyncio,json,os,hashlib,pathlib
from datetime import date
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.attendance import DailyAttendance
from app.models.rule_version import AttendanceRuleVersion,OvertimeExecutionEvent
from app.services.attendance_freshness import status
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
async def main():
 async with get_sessionmaker()() as db:
  stage=os.environ['CHECK_STAGE']
  all_rows=(await db.execute(select(DailyAttendance).order_by(DailyAttendance.id))).scalars().all();assert len(all_rows)==30
  daily=next(r for r in all_rows if r.work_date==date(2026,11,2))
  digest=hashlib.sha256(json.dumps([[str(getattr(r,c.name)) for c in DailyAttendance.__table__.columns] for r in all_rows],sort_keys=True).encode()).hexdigest()
  n=(await db.execute(select(func.count(AttendanceRuleVersion.id)))).scalar_one()
  events=(await db.execute(select(OvertimeExecutionEvent).order_by(OvertimeExecutionEvent.id))).scalars().all()
  _,pending=await status(db,[1],date(2026,11,1),date(2026,11,30))
  expected={'baseline':(0,0,0,77),'saved':(1,0,0,77),'enabled':(1,1,1,77),'calculated':(1,1,0,60),'stopped':(1,2,1,60),'failed':(1,2,1,60),'re-enabled':(1,3,1,60),'resumed':(1,3,0,60)}[stage]
  assert (n,len(events),len(pending),daily.workday_ot_minutes)==expected
  assert daily.actual_minutes==557 and daily.standard_minutes==480
  if stage in ('baseline','saved','enabled'):assert daily.overtime_basis is None
  else:assert daily.overtime_basis['raw_minutes']==77 and daily.overtime_basis['effective_minutes']==60
  state=pathlib.Path('/tmp/ot-demo-calculated-digest.txt')
  if stage=='calculated':state.write_text(digest)
  if stage in ('stopped','failed','re-enabled'):assert digest==state.read_text()
  print(json.dumps({'status':'PASS','stage':stage,'version_count':n,'event_count':len(events),'pending_count':len(pending),'raw_minutes':77,'effective_minutes':daily.workday_ot_minutes,'daily_digest':digest,'rule_version':daily.rule_version,'overtime_basis':daily.overtime_basis},ensure_ascii=False))
asyncio.run(main())
