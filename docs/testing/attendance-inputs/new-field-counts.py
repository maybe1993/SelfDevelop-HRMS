import asyncio,json
from sqlalchemy import text
from app.core.db import get_sessionmaker
async def main():
 async with get_sessionmaker()() as db:
  counts={table:(await db.execute(text('select count(*) from '+table))).scalar_one() for table in ['attendance_change']}
  counts['daily_with_new_basis']=(await db.execute(text('select count(*) from daily_attendance where basis_event_id is not null'))).scalar_one()
  counts['payroll_with_new_reference']=(await db.execute(text('select count(*) from payroll_detail where attendance_snapshot is not null'))).scalar_one()
  counts['daily_with_input_signature']=(await db.execute(text('select count(*) from daily_attendance where input_signature is not null'))).scalar_one()
  counts['monthly_with_input_snapshot']=(await db.execute(text('select count(*) from attendance_month_summary where input_snapshot is not null'))).scalar_one()
  assert all(n==0 for n in counts.values()),counts
  print(json.dumps({'status':'PASS','formal_no_history_stamped_current':True,'counts':counts}))
asyncio.run(main())
