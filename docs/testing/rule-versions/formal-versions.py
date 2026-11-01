import asyncio,json
from sqlalchemy import select,func,text
from app.core.db import get_sessionmaker
from app.models.rule_version import AttendanceRuleVersion
async def main():
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  n=(await db.execute(select(func.count(AttendanceRuleVersion.id)))).scalar_one()
  assert n==0
  print(json.dumps({'status':'PASS','formal_version_count':n,'historical_settings_not_published':True}))
asyncio.run(main())
