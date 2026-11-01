import asyncio,json,os
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.rule_version import AttendanceRuleVersion
from app.models.attendance import DailyAttendance
from app.services.rule_versions import select_version,validate_version
from datetime import date
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
async def main():
 async with get_sessionmaker()() as db:
  rows=(await db.execute(select(AttendanceRuleVersion).order_by(AttendanceRuleVersion.id))).scalars().all()
  expected=int(os.environ['EXPECTED_COUNT']);assert len(rows)==expected
  for r in rows:validate_version(r)
  if expected:
   r=select_version(rows,employee_id=1,department_id=1,position_id=1,work_date=date(2026,11,15),rule_type='workday')
   assert r.source_id==(2 if expected==2 else 1)
   assert select_version(rows,employee_id=1,department_id=1,position_id=1,work_date=date(2026,12,1),rule_type='workday') is None
  assert (await db.execute(select(func.count(DailyAttendance.id)))).scalar_one()==0
  print(json.dumps({'status':'PASS','versions':len(rows),'selected_source_id':r.source_id if expected else None,'outside_interval_has_no_default':True,'daily_rows':0}))
asyncio.run(main())
