"""服务器隔离演示数据；账号口令与签名密钥均从受保护环境读取。"""
import asyncio,os
from datetime import datetime,timezone
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.attendance import AttendanceShift
async def main():
    s=get_settings();assert s.DATABASE_URL.endswith('/hs03_demo')
    engine=create_async_engine(s.DATABASE_URL)
    async with AsyncSession(engine,expire_on_commit=False) as db:
        dept=Department(code='HS03',name='导入演示部门');db.add(dept);await db.flush()
        employees=[Employee(employee_no='HS03_'+code,name='隔离导入员工'+code,department_id=dept.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc)) for code in ['A','B']]
        admin_role=Role(code='demo_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company')
        employee_role=Role(code='demo_employee',name='演示员工',status='active',data_scope_type='self')
        db.add_all(employees+[admin_role,employee_role]);await db.flush()
        for code in ['portal:access','employee:read','attendance:read','attendance:import']:
            perm=Permission(code=code,name=code,module='demo');db.add(perm);await db.flush()
            db.add(RolePermission(role_id=employee_role.id,permission_id=perm.id))
        for name,role,employee in [('admin',admin_role,None),('E002',employee_role,employees[0].id)]:
            u=User(username=name,password_hash=hash_password(os.environ['HS03_DEMO_PASSWORD']),employee_id=employee,status='active',must_change_password=False)
            db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id))
        db.add(AttendanceShift(code='HS03',name='导入验证班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,standard_minutes=480))
        await db.commit()
    await engine.dispose();print('两个合成员工和admin/E002已准备；无正式资料。')
asyncio.run(main())
