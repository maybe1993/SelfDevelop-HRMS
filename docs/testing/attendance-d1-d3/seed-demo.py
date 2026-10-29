"""服务器隔离演示；所有日期、员工及旧结果均为合成资料。"""
import asyncio,os
from datetime import datetime,timezone,date,timedelta
from decimal import Decimal
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.attendance import AttendanceShift,ShiftSchedule,DailyAttendance,LeaveRecord
async def main():
 s=get_settings();assert s.DATABASE_URL.endswith('/attendance_d1_d3_demo')
 engine=create_async_engine(s.DATABASE_URL)
 async with AsyncSession(engine,expire_on_commit=False) as db:
  d=Department(code='DEMO',name='隔离排班演示');db.add(d);await db.flush()
  people=[Employee(employee_no=no,name=name,department_id=d.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc)) for no,name in [('DEMO_A','演示白班员工'),('DEMO_B','演示夜班员工')]];db.add_all(people)
  roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
  for code in ['portal:access','employee:read','attendance:read']:
   perm=Permission(code=code,name=code,module='demo');db.add(perm);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=perm.id))
  for name,role,eid in [('admin',roles[0],None),('E002',roles[1],people[0].id)]:
   u=User(username=name,employee_id=eid,password_hash=hash_password(os.environ['ATTENDANCE_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id))
  shifts=[AttendanceShift(code='D',name='演示白班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,standard_minutes=480),AttendanceShift(code='N',name='演示夜班',start_minute=1320,end_minute=420,break_start_minute=120,break_end_minute=180,standard_minutes=480,crosses_midnight=True),AttendanceShift(code='R',name='演示休息班',start_minute=540,end_minute=1080,shift_kind='rest',standard_minutes=0)];db.add_all(shifts);await db.flush()
  for n in range(31):
   day=date(2026,10,1)+timedelta(days=n)
   for i,e in enumerate(people):
    if i==1 and day==date(2026,10,25):continue
    shift=shifts[2] if day.weekday()>=5 else shifts[i]
    db.add(ShiftSchedule(employee_id=e.id,work_date=day,shift_id=shift.id,source='manual'))
  db.add(DailyAttendance(employee_id=people[0].id,work_date=date(2026,10,20),shift_id=shifts[0].id,actual_minutes=123,leave_minutes=1440,standard_minutes=480))
  for emp,start,end,a,b in [(people[0],date(2026,10,20),date(2026,10,20),0,1440),(people[1],date(2026,10,20),date(2026,10,21),840,600)]:
   db.add(LeaveRecord(employee_id=emp.id,leave_type='personal',start_date=start,end_date=end,start_minute=a,end_minute=b,status='approved',leave_days=Decimal('1')))
  await db.commit()
 await engine.dispose();print('两个合成员工、61条排班、2条请假及1条旧结果已准备。缺少DEMO_B的10月25日休息排班。')
asyncio.run(main())
