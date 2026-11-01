"""仅隔离演示：一位合成员工、当天打卡和首批规则；不创建工资资料。"""
import asyncio,os,json
from datetime import datetime,timezone,date,timedelta
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.attendance import OvertimeRule,AttendanceShift,ShiftSchedule,PunchRecord
from app.services.overtime_execution import FIXED
async def main():
 s=get_settings();assert s.DATABASE_URL.endswith('/request_contract_demo')
 engine=create_async_engine(s.DATABASE_URL)
 async with AsyncSession(engine,expire_on_commit=False) as db:
  d=Department(code='OT-DEMO',name='加班分钟演示部门',status='active',level=1);db.add(d);await db.flush()
  emp=Employee(employee_no='E002',name='加班分钟演示员工',department_id=d.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(emp);await db.flush()
  roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
  for code in ['portal:access','attendance:read']:
   perm=Permission(code=code,name=code,module='demo');db.add(perm);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=perm.id))
  for name,role,eid in [('admin',roles[0],None),('E002',roles[1],emp.id)]:
   u=User(username=name,employee_id=eid,password_hash=hash_password(os.environ['REQUEST_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id))
  shift=AttendanceShift(code='OT-DAY',name='演示当天八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush()
  for i in range(30):db.add(ShiftSchedule(employee_id=emp.id,work_date=date(2026,11,1)+timedelta(days=i),shift_id=shift.id))
  for typ,minute in [('punch_in',540),('punch_out',1157)]:db.add(PunchRecord(employee_id=emp.id,work_date=date(2026,11,2),punch_type=typ,punch_minute=minute,source_system='OT-DEMO',external_id=typ,content_hash='a'*64))
  db.add(OvertimeRule(code='ot_demo',name='当天加班分钟演示',rule_type='workday',scope_values=json.dumps([emp.id]),**FIXED,ratio=1.5,compensatory_ratio=1,min_apply_hours=0,min_minutes=30,step_minutes=30,round_minutes=30,max_minutes_per_day=0,status='active'))
  await db.commit()
 await engine.dispose();print('PASS：隔离admin/E002、1位合成员工、30天排班、2条打卡及1条未启用规则已准备。')
asyncio.run(main())
