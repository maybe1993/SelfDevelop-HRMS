"""仅供服务器隔离演示环境；不接受线上数据库名称。口令由环境临时注入。"""
"""员工/薪资范围：真实 PostgreSQL 上的合成资料，用例结束回滚。

只允许隔离数据库；完整应用路由验证，不读取现有业务资料。
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import secrets
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_principal
from app.core import cache
from app.core.config import get_settings
from app.core.db import get_session
from app.core.security import hash_password
from app.main import app
from app.models.hr import Contract, SalaryProfile
from app.models.payroll import PayrollDetail, PayrollTask, PayslipIssue, SalaryItem, SalaryScheme
from app.models.system import Department, Employee, Permission, Role, RolePermission, User, UserRole
from app.services.payroll_state import idempotency_key
from app.services.permissions import Principal

from app.models.system import DataScopeRule
import asyncio
import os

async def main():
    from sqlalchemy.engine import make_url
    settings=get_settings()
    assert make_url(settings.DATABASE_URL).database.startswith('hs01_demo'), '只能写入隔离演示库'
    password=os.environ['HS01_DEMO_PASSWORD']
    engine=create_async_engine(settings.DATABASE_URL,poolclass=NullPool)
    async with AsyncSession(engine,expire_on_commit=False) as db:
        prefix = 'HS01-' + secrets.token_hex(5)
        departments = [Department(code=prefix+'-A', name='演示甲部', level=1, status='active'),
                       Department(code=prefix+'-B', name='演示乙部', level=1, status='active')]
        db.add_all(departments); await db.flush()
        child = Department(code=prefix+'-A1', name='演示甲部下级', parent_id=departments[0].id, level=2, status='active')
        db.add(child); await db.flush()
        depts = [departments[0].id, departments[0].id, child.id, departments[1].id, None]
        people = [Employee(employee_no=prefix+f'-{i}', name=f'隔离员工{i}', department_id=dept,
                           hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc), status='active') for i, dept in enumerate(depts)]
        db.add_all(people); await db.flush()
        scheme = SalaryScheme(code=prefix, name='隔离月薪方案', version='v1', status='published', effective_from=date(2025, 1, 1))
        db.add(scheme); await db.flush()
        db.add(SalaryItem(scheme_id=scheme.id, code='BASE', name='基本工资', formula='base_salary', item_type='income', calc_order=1))
        contracts = []
        for i, emp in enumerate(people):
            c = Contract(employee_id=emp.id, contract_no=prefix+f'-C{i}', start_date=date(2025, 1, 1),
                         end_date=date.today()+timedelta(days=15), contract_type='fixed_term', terminated=False)
            contracts.append(c); db.add(c)
            db.add(SalaryProfile(employee_id=emp.id, effective_from=date(2025, 1, 1), monthly_salary=Decimal('10000'), status='active'))
        tasks, details = [], []
        for month, indices in [('01', [0, 1, 2, 3, 4]), ('02', [0, 1]), ('03', [3])]:
            t = PayrollTask(period='2026-'+month, scheme_id=scheme.id, status='locked', rule_version='v1',
                            idempotency_key=idempotency_key(scheme.id, '2026-'+month, 'v1'),
                            created_by=people[0].id, employee_count=len(indices),
                            total_net=sum(Decimal((i+1)*10) for i in indices), total_tax=sum(Decimal(i+1) for i in indices))
            db.add(t); await db.flush(); tasks.append(t)
            for i in indices:
                d = PayrollDetail(task_id=t.id, employee_id=people[i].id, period=t.period, status='locked',
                                  gross_pay=Decimal('100'), taxable_income=Decimal('80'),
                                  net_pay=Decimal((i+1)*10), tax=Decimal(i+1))
                db.add(d); await db.flush(); details.append(d)
        await db.flush()

        permissions=['employee:read','employee:write','payroll:read','payroll:lock','payroll:issue_payslip','portal:access']
        perm_ids=[]
        for code in permissions:
            perm=Permission(code=code,name=code,module='isolated-demo');db.add(perm);await db.flush();perm_ids.append(perm.id)
        for username,scope in [('admin','company'),('E002','self'),('dept_user','dept'),('tree_user','dept_and_children'),('custom_user','dept_custom'),('company_user','company')]:
            role=Role(code=username.lower(),name='演示-'+username,is_super=username=='admin',data_scope_type=scope,status='active')
            db.add(role);await db.flush()
            for pid in perm_ids: db.add(RolePermission(role_id=role.id,permission_id=pid))
            if scope=='dept_custom': db.add(DataScopeRule(role_id=role.id,scope_type=scope,target_department_id=departments[1].id))
            user=User(username=username,display_name='隔离演示-'+username,employee_id=None if username=='admin' else people[0].id,
                      password_hash=hash_password(password),must_change_password=False,status='active')
            db.add(user);await db.flush();db.add(UserRole(user_id=user.id,role_id=role.id))
        await db.commit()
        print('隔离演示资料已准备，5名合成员工；未使用线上资料。')
    await engine.dispose()

asyncio.run(main())
