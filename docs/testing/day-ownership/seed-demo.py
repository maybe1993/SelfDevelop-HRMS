import asyncio,os,json
from datetime import date,datetime,timedelta,timezone
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.approval import FlowTemplate,FlowTemplateVersion
from app.models.attendance import AttendanceShift,ShiftSchedule,OvertimeRule,PunchRecord
async def main():
 s=get_settings();assert s.DATABASE_URL.endswith('/request_contract_demo')
 engine=create_async_engine(s.DATABASE_URL)
 async with AsyncSession(engine,expire_on_commit=False) as db:
  d=Department(code='OTS-DEMO',name='加班来源演示部门',status='active',level=1);db.add(d);await db.flush()
  emp=Employee(employee_no='E002',name='加班来源演示员工',department_id=d.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(emp);await db.flush()
  roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
  for code in ['portal:access','attendance:read']:
   p=Permission(code=code,name=code,module='demo');db.add(p);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=p.id))
  for name,role,eid in [('admin',roles[0],None),('E002',roles[1],emp.id)]:
   u=User(username=name,employee_id=eid,password_hash=hash_password(os.environ['REQUEST_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id))
  t=FlowTemplate(business_type='overtime',name='加班来源演示审批',status='published');db.add(t);await db.flush()
  v=FlowTemplateVersion(template_id=t.id,version=1,published=True,definition={'nodes':[{'id':'review','type':'approval','name':'管理员核对','approver_rule':{'type':'specified_user','user_ids':[1]}},{'id':'end','type':'end'}],'config':{'auto_pass_same_person':False}},variables=[]);db.add(v);await db.flush();t.current_version_id=v.id
  shift=AttendanceShift(code='OTS-DAY',name='演示八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush()
  for n in range(-1,31):db.add(ShiftSchedule(employee_id=emp.id,work_date=date(2026,11,1)+timedelta(days=n),shift_id=shift.id))
  from app.services.overtime_execution import FIXED
  fields=dict(FIXED,judge_mode='approval_n_punch_intersection',need_approval=True)
  db.add(OvertimeRule(code='oti_demo',name='跨天审批交集演示',rule_type='workday',scope_values=json.dumps([emp.id]),**fields,ratio=1.5,compensatory_ratio=1,min_apply_hours=0,min_minutes=30,step_minutes=30,round_minutes=30,max_minutes_per_day=0,status='active'))
  for kind,minute in [('punch_in',540),('punch_out',1560)]:db.add(PunchRecord(employee_id=emp.id,work_date=date(2026,11,3),punch_type=kind,punch_minute=minute,source_system='OTI-DEMO',external_id=kind,content_hash='a'*64))
  await db.commit()
 await engine.dispose();print('PASS：仅隔离admin/E002、1位合成员工、32天排班、管理员审批模板，无工资资料。')
asyncio.run(main())
