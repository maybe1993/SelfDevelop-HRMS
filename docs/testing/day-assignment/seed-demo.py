import asyncio,os
from datetime import date,datetime,timedelta,timezone
from sqlalchemy.ext.asyncio import create_async_engine,AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.models.system import User,Role,UserRole,Permission,RolePermission,Department,Employee
from app.models.attendance import AttendanceShift,ShiftSchedule,PunchRecord


async def main():
    s=get_settings();assert s.DATABASE_URL.endswith('/request_contract_demo')
    engine=create_async_engine(s.DATABASE_URL)
    async with AsyncSession(engine,expire_on_commit=False) as db:
        d=Department(code='ASSIGN-DEMO',name='归属演示部门',status='active',level=1);db.add(d);await db.flush()
        emp=Employee(employee_no='E002',name='归属演示员工',department_id=d.id,status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(emp);await db.flush()
        roles=[Role(code='super_admin',name='演示管理员',is_super=True,status='active',data_scope_type='company'),Role(code='demo_employee',name='本人演示',status='active',data_scope_type='self')];db.add_all(roles);await db.flush()
        for code in ['portal:access','attendance:read']:
            p=Permission(code=code,name=code,module='demo');db.add(p);await db.flush();db.add(RolePermission(role_id=roles[1].id,permission_id=p.id))
        for name,role,eid in [('admin',roles[0],None),('E002',roles[1],emp.id)]:
            u=User(username=name,employee_id=eid,password_hash=hash_password(os.environ['REQUEST_DEMO_PASSWORD']),status='active',must_change_password=False);db.add(u);await db.flush();db.add(UserRole(user_id=u.id,role_id=role.id))
        shift=AttendanceShift(code='ASSIGN-NIGHT',name='演示跨夜班',start_minute=1320,end_minute=360,end_day_offset=1,break_start_minute=180,break_end_minute=210,status='active');db.add(shift);await db.flush()
        for n in range(-1,31):db.add(ShiftSchedule(employee_id=emp.id,work_date=date(2026,11,1)+timedelta(days=n),shift_id=shift.id))
        for kind,minute in [('punch_in',1320),('punch_out',1800)]:db.add(PunchRecord(employee_id=emp.id,work_date=date(2026,11,4),punch_type=kind,punch_minute=minute,source_system='ASSIGN-DEMO',external_id=kind,content_hash='a'*64))
        await db.commit()
    await engine.dispose();print('PASS：仅隔离admin/E002、1位合成员工、32天排班、2条明确跨夜卡，无审批、加班版本或工资资料。')
asyncio.run(main())
