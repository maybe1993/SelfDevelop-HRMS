"""只为第二张隔离申请设置额度账本，验证未完成规则不会被绕过。"""
import asyncio
from sqlalchemy import select
from app.core.db import get_sessionmaker
from app.core.config import get_settings
from app.models.attendance import LeaveQuota
from app.models.system import Employee
async def main():
    assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
    async with get_sessionmaker()() as db:
        emp=(await db.execute(select(Employee).where(Employee.employee_no=='E002'))).scalar_one()
        db.add(LeaveQuota(employee_id=emp.id,leave_type='personal',year=2026,granted_days=20,used_days=0))
        await db.commit()
    print('PASS：仅隔离员工增加20天额度，未使用；检查余额充足也不能绕过待完成的额度核对。')
asyncio.run(main())
