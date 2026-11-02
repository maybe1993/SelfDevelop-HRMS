import asyncio,json
from sqlalchemy import select,func,text
from app.core.db import get_sessionmaker
from app.models.approval import OvertimeApprovalEffect
from app.models.attendance import AttendanceChange
async def main():
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  n=(await db.execute(select(func.count(OvertimeApprovalEffect.instance_id)))).scalar_one()
  refs=(await db.execute(select(func.count(AttendanceChange.id)).where(AttendanceChange.special_record_id.is_not(None)))).scalar_one()
  assert n==refs==0
  print(json.dumps({'status':'PASS','formal_new_receipts':n,'new_special_change_references':refs,'historical_sources_not_backfilled':True}))
asyncio.run(main())
