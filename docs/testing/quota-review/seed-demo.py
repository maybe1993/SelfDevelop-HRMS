"""仅服务器隔离演示：直属上级与管理员两级流程，口令由环境注入。"""
import asyncio,os
from datetime import datetime,timezone
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.approval import FlowTemplate,FlowTemplateVersion
from app.models.attendance import AttendanceShift,ShiftSchedule,LeaveQuota,LeaveRecord
from datetime import date,timedelta
async def main():
 s=get_settings();assert s.DATABASE_URL.endswith('/request_contract_demo')
 engine=create_async_engine(s.DATABASE_URL)
 async with AsyncSession(engine,expire_on_commit=False) as db:
  d=Department(code='DEMO',name='隔离申请演示');db.add(d);await db.flush()
  boss=Employee(employee_no='E001',name='演示直属上级',department_id=d.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(boss);await db.flush()
  emp=Employee(employee_no='E002',name='演示申请员工',department_id=d.id,manager_id=boss.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(emp)
  roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
  for code in ['portal:access','employee:read','attendance:read']:
   perm=Permission(code=code,name=code,module='demo');db.add(perm);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=perm.id))
  users=[]
  for name,role,eid in [('admin',roles[0],None),('E002',roles[1],emp.id),('emp01',roles[1],boss.id)]:
   u=User(username=name,employee_id=eid,password_hash=hash_password(os.environ['REQUEST_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id));users.append(u)
  for kind in ['leave','overtime','business_trip','outing','compensatory','makeup']:
   t=FlowTemplate(business_type=kind,name='申请契约演示-'+kind,status='published');db.add(t);await db.flush()
   v=FlowTemplateVersion(template_id=t.id,version=1,published=True,definition={'config':{'auto_pass_same_person':False},'nodes':[{'id':'manager','type':'approval','name':'直属上级审核','approver_rule':{'type':'direct_manager'}},{'id':'admin','type':'approval','name':'管理员复核','approver_rule':{'type':'specified_user','user_ids':[users[0].id]}},{'id':'end','type':'end'}]},variables=[]);db.add(v);await db.flush();t.current_version_id=v.id
  shift=AttendanceShift(code='DEMO-DAY',name='演示八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush()
  for n in range(9):db.add(ShiftSchedule(employee_id=emp.id,work_date=date(2026,11,1)+timedelta(days=n),shift_id=shift.id))
  db.add(LeaveQuota(employee_id=emp.id,leave_type='annual',year=2026,granted_days=3,used_days=0))
  db.add(LeaveRecord(employee_id=emp.id,leave_type='annual',start_date=date(2026,10,1),end_date=date(2026,10,1),start_minute=0,end_minute=1440,leave_days=1,status='approved',reason='合成旧账核对'))
  await db.commit()
 await engine.dispose();print('两个合成员工、admin/E002/emp01与六类两级审批模板已准备，无正式资料。')
asyncio.run(main())
