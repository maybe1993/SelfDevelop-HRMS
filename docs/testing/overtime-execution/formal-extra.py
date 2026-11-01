import asyncio,json
from sqlalchemy import select,func,text
from app.core.db import get_sessionmaker
from app.models.rule_version import AttendanceRuleVersion,OvertimeExecutionEvent
from app.models.attendance import DailyAttendance
async def main():
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  versions=(await db.execute(select(func.count(AttendanceRuleVersion.id)))).scalar_one()
  events=(await db.execute(select(func.count(OvertimeExecutionEvent.id)))).scalar_one()
  populated=(await db.execute(select(func.count(DailyAttendance.id)).where(DailyAttendance.overtime_basis.is_not(None)))).scalar_one()
  # SQL JSON nullable列为SQL NULL，历史不补写；不是JSON文字null。
  assert versions==events==populated==0
  print(json.dumps({'status':'PASS','formal_versions':versions,'formal_execution_events':events,'populated_new_basis_column':populated,'historical_values_not_backfilled':True}))
asyncio.run(main())
