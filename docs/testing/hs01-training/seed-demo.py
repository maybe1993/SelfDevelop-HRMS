"""仅服务器隔离演示库；测试口令由受保护环境注入。"""
import asyncio,os,json
from datetime import datetime,timezone,date
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.training import TrainingCourse,TrainingPlan,TrainingEnrollment
from app.models.attendance import AttendanceGroup,AttendancePeriod,AttendanceExempt
async def main():
 s=get_settings();assert s.DATABASE_URL.endswith('/hs01_training_demo')
 engine=create_async_engine(s.DATABASE_URL)
 async with AsyncSession(engine,expire_on_commit=False) as db:
  depts=[Department(code='DEMO_'+v,name='隔离演示'+v+'部') for v in ['A','B']];db.add_all(depts);await db.flush()
  people=[Employee(employee_no=no,name=name,department_id=d.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc)) for no,name,d in [('DEMO_A','演示甲员工',depts[0]),('DEMO_B','演示乙员工',depts[1])]];db.add_all(people)
  roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人范围演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
  for code in ['portal:access','employee:read','training:read','training:write','attendance:read','attendance:write']:
   perm=Permission(code=code,name=code,module='demo');db.add(perm);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=perm.id))
  users=[]
  for name,role,eid in [('admin',roles[0],None),('E002',roles[1],people[0].id),('emp01',roles[1],people[1].id)]:
   u=User(username=name,display_name=name+'演示账号',employee_id=eid,password_hash=hash_password(os.environ['HS01_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id));users.append(u)
  c=TrainingCourse(code='DEMO',name='权限检查演示课程',status='published');db.add(c);await db.flush()
  p=TrainingPlan(course_id=c.id,title='权限检查演示培训',training_date=date(2026,11,1),capacity=10,status='published');db.add(p);await db.flush()
  db.add(TrainingEnrollment(plan_id=p.id,employee_id=people[1].id,status='enrolled'))
  for name,indices,specialist in [('本人可见分组',[0],users[1].id),('其他部门分组',[1],users[2].id),('混合人员分组',[0,1],users[2].id)]:
   db.add(AttendanceGroup(name=name,scope_type='employee',scope_values=json.dumps([people[i].id for i in indices]),specialist_user_id=specialist))
  for i,e in enumerate(people):
   db.add(AttendancePeriod(name='隔离周期'+str(i),start_day=1,end_day=31,exclude_employee_ids=json.dumps([e.id])))
   db.add(AttendanceExempt(target_type='employee',target_id=e.id,reason='隔离测试'))
  await db.commit()
 await engine.dispose();print('admin/E002/emp01与两部门合成资料已准备，无正式资料。')
asyncio.run(main())
