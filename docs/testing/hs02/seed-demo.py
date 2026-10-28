"""只创建独立演示库的登录验证账号；临时口令从环境注入。"""
import asyncio,os
from datetime import datetime,timezone
from sqlalchemy.ext.asyncio import AsyncSession,create_async_engine
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import Department,Employee,User,Role,Permission,RolePermission,UserRole
async def main():
    settings=get_settings();assert settings.DATABASE_URL.endswith('/hs02_demo')
    engine=create_async_engine(settings.DATABASE_URL)
    async with AsyncSession(engine,expire_on_commit=False) as db:
        dept=Department(code='HS02_DEMO',name='登录演示部门');db.add(dept);await db.flush()
        employee=Employee(employee_no='HS02_DEMO',name='登录验证员工',department_id=dept.id,hire_date=datetime(2025,1,1,tzinfo=timezone.utc),status='active')
        role=Role(code='hs02_demo',name='登录演示角色',data_scope_type='self',status='active')
        db.add_all([employee,role]);await db.flush()
        for code in ['portal:access','employee:read']:
            permission=Permission(code=code,name=code,module='demo');db.add(permission);await db.flush()
            db.add(RolePermission(role_id=role.id,permission_id=permission.id))
        user=User(username='HS02_DEMO',employee_id=employee.id,password_hash=hash_password(os.environ['HS02_DEMO_PASSWORD']),must_change_password=True,status='active')
        db.add(user);await db.flush();db.add(UserRole(user_id=user.id,role_id=role.id));await db.commit()
    await engine.dispose();print('独立演示账号已准备，必须改密；未写入正式数据库。')
asyncio.run(main())
