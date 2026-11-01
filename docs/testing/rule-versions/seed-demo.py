"""仅本轮隔离演示，口令从独立环境注入；不使用正式资料。"""
import asyncio,os,json
from datetime import datetime,timezone
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee,Position
from app.models.attendance import OvertimeRule
async def main():
 s=get_settings();assert s.DATABASE_URL.endswith('/request_contract_demo')
 engine=create_async_engine(s.DATABASE_URL)
 async with AsyncSession(engine,expire_on_commit=False) as db:
  d=Department(code='RULE-DEMO',name='规则核对演示部门',status='active',level=1);db.add(d);await db.flush()
  pos=Position(code='RULE-DEMO',name='规则核对演示职位',department_id=d.id,status='active');db.add(pos);await db.flush()
  emp=Employee(employee_no='E002',name='规则核对演示员工',department_id=d.id,position_id=pos.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(emp);await db.flush()
  roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
  for code in ['portal:access','attendance:read']:
   perm=Permission(code=code,name=code,module='demo');db.add(perm);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=perm.id))
  for name,role,eid in [('admin',roles[0],None),('E002',roles[1],emp.id)]:
   u=User(username=name,employee_id=eid,password_hash=hash_password(os.environ['REQUEST_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id))
  for code,name,scope,ids,kind in [('dept','部门核对规则','department',[d.id],'workday'),('person','人员优先规则','employee',[emp.id],'workday'),('conflict','同级冲突规则','employee',[emp.id],'workday'),('empty','空范围待核对','department',[],'holiday')]:
   db.add(OvertimeRule(code=code,name=name,scope_type=scope,scope_values=json.dumps(ids),rule_type=kind,status='active'))
  await db.commit()
 await engine.dispose();print('隔离admin/E002、1位合成员工及4条演示规则已准备，无工资或正式资料。')
asyncio.run(main())
