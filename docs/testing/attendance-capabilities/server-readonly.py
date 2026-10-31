"""正式容器只读核对；不输出人员、规则内容、运行口令或业务金额。"""
import asyncio,json
from sqlalchemy import text
from app.core.db import get_sessionmaker
from app.models import attendance as models
async def main():
 async with get_sessionmaker()() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  out={'mode':'READ ONLY','configuration_counts':{}}
  for name in ['AttendanceShift','HolidayCalendar','AttendanceRule','OvertimeRule','WorkCalendar','AttendanceGroup','PunchMethod','MakeupRule','AttendancePeriod','ExceptionAlertRule','ScheduleCompliance','AttendanceExempt','ComprehensiveHoursRule','OutingRule','LeaveType']:
   table=getattr(models,name).__table__
   row={'total':(await db.execute(text('select count(*) from '+table.name))).scalar_one()}
   if 'status' in table.c:row['status_counts']=dict((await db.execute(text('select status,count(*) from '+table.name+' group by status'))).all())
   if 'locked' in table.c:row['locked_count']=(await db.execute(text('select count(*) from '+table.name+' where locked'))).scalar_one()
   out['configuration_counts'][name]=row
  out['migration']=(await db.execute(text('select version_num from alembic_version'))).scalar_one()
  out['shift_offset_nonzero']=(await db.execute(text('select count(*) from attendance_shift where start_day_offset<>0 or end_day_offset<>0'))).scalar_one()
  out['daily_rule_versions']=dict((await db.execute(text('select rule_version,count(*) from daily_attendance group by rule_version'))).all())
  await db.rollback()
 print(json.dumps(out,ensure_ascii=False,indent=2))
asyncio.run(main())
