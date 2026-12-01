"""为 0074 独立 Safari 站准备两名虚构员工的原始资料。由同目录的 run.py 调用。"""
import asyncio
import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from httpx import AsyncClient
from sqlalchemy import delete, select, text

import app.models
from app.core.db import get_sessionmaker
from app.core.security import hash_password
from app.models.attendance import AttendancePeriod, AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail, SalaryItem, SalaryScheme
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import Department, Employee, Permission, Position, Role, RolePermission, User, UserRole
from app.services.payroll_rate_segments import salary_basis, apply_segments
from app.services.payroll_tax import SPECIAL_DEDUCTION_MONTHLY, TAX_BRACKETS
from app.services.payroll_tax_settlement import BALANCES


FIRST = date(2026, 10, 26)
LAST = date(2026, 11, 30)
EXTRA = {FIRST, date(2026, 11, 16), date(2026, 11, 26), LAST}
REST = {date(2026, 11, 27), date(2026, 11, 28)}
FLEX = {date(2026, 10, 22): 1170, date(2026, 10, 23): 1140}
CODE = 'PER74'
DATA = json.load(sys.stdin)
STEPS = {'seed', 'attendance'}
assert DATA['step'] in STEPS and DATA['username'] == 'per74_employee'
factory = get_sessionmaker()


async def check_database(db):
    row = (await db.execute(text(
        'SELECT host(inet_server_addr()), (SELECT version_num FROM alembic_version), current_database()'
    ))).one()
    assert row[0] in DATA['database_ips'] and row[1] == '0074_payroll_attendance_period' and row[2] == DATA['database_name']


async def seed():
    async with factory() as db, db.begin():
        await check_database(db)
        assert not await db.scalar(select(Department.id).where(Department.code == CODE))
        assert not await db.scalar(select(Employee.id).where(Employee.employee_no.in_(['PER74-A', 'PER74-X'])))
        assert not await db.scalar(select(User.id).where(User.username == DATA['username']))
        department = Department(code=CODE, name='工资周期演示组', level=1)
        db.add(department)
        await db.flush()
        department.path = f'/{department.id}/'
        active_pos = Position(code='PER74-A', name='自然月演示岗位', department_id=department.id)
        left_pos = Position(code='PER74-X', name='跨月演示岗位', department_id=department.id)
        db.add_all([active_pos, left_pos])
        await db.flush()
        people = [
            Employee(employee_no='PER74-A', name='周期演示在职员工', department_id=department.id, position_id=active_pos.id,
                     status='active', hire_date=datetime(2026, 10, 22, tzinfo=timezone.utc)),
            Employee(employee_no='PER74-X', name='周期演示离职员工', department_id=department.id, position_id=left_pos.id,
                     status='left', hire_date=datetime(2026, 10, 1, tzinfo=timezone.utc),
                     leave_date=datetime(2026, 11, 30, tzinfo=timezone.utc), last_pay_date=LAST),
        ]
        db.add_all(people)
        await db.flush()
        account = User(username=DATA['username'], display_name=people[0].name, employee_id=people[0].id,
                       password_hash=hash_password(DATA['password']), must_change_password=False)
        personal_role = Role(code='per74_own', name='演示员工本人', data_scope_type='self')
        prep_role = Role(code='per74_calc', name='演示组考勤准备', data_scope_type='dept')
        db.add_all([account, personal_role, prep_role])
        await db.flush()
        for role, code in [(personal_role, 'portal:access'), (prep_role, 'attendance:calculate')]:
            permission_id = (await db.scalars(select(Permission.id).where(Permission.code == code))).one()
            db.add(RolePermission(role_id=role.id, permission_id=permission_id))
        db.add(UserRole(role_id=personal_role.id, user_id=account.id))
        for name, start, end, pos in [('演示自然月', 1, 31, active_pos), ('演示上月26日至本月25日', 26, 56, left_pos)]:
            db.add(AttendancePeriod(name=name, start_day=start, end_day=end, cross_month=end>31, scope_type='position',
                                    scope_values=json.dumps([pos.id]), is_default=False, status='active'))
        work = AttendanceShift(code='PER74-W', name='演示九点至十八点', start_minute=540, end_minute=1080,
                               break_start_minute=720, break_end_minute=780, status='active')
        flex = AttendanceShift(code='PER74-F', name='演示弹性班（允许晚到60分钟）', shift_kind='flexible', flexible_minutes=60,
                               start_minute=540, end_minute=1080, break_start_minute=720, break_end_minute=780, status='active')
        rest = AttendanceShift(code='PER74-R', name='演示休息日', shift_kind='rest', start_minute=0, end_minute=0, status='active')
        scheme = SalaryScheme(code=CODE, name='演示跨月工资和离职尾款', status='published', version='v1', effective_from=date(2026, 1, 1))
        insurance = SiPolicy(code=CODE, name='仅用于演示员工的参保政策', effective_from=date(2026, 1, 1), status='active')
        tax = PayrollTaxPolicy(name='仅用于演示员工的个税设置', effective_from=date(2026, 1, 1), source='0074 独立站虚构样例',
            created_by=account.id, parameters=dict(monthly_threshold='5000', brackets=[
                dict(lower=str(b.lower), upper=None if b.upper is None else str(b.upper), rate=str(b.rate),
                     quick_deduction=str(b.quick_deduction)) for b in TAX_BRACKETS]))
        db.add_all([work, rest, flex, scheme, insurance, tax])
        await db.flush()
        for order, (code, name, formula, kind) in enumerate([
            ('MONTHLY', '月薪标准', 'ROUND((base_salary),2)', 'statistical'),
            ('BASE', '基本工资', 'ROUND(MONTHLY,2) - hourly_rate * absent_minutes / 60', 'income'),
            ('OT', '工作日加班费', 'workday_ot_pay', 'income'),
            ('SIHF', '个人社保公积金', 'si_employee + hf_employee', 'deduction'),
        ]):
            db.add(SalaryItem(scheme_id=scheme.id, code=code, name=name, formula=formula, item_type=kind, calc_order=order))
        for kind in ['pension', 'medical', 'unemployment', 'work_injury', 'maternity', 'housing']:
            db.add(SiPolicyRate(policy_id=insurance.id, kind=kind, employee_rate=Decimal('.01'), employer_rate=Decimal('.01'),
                                base_floor=1000, base_ceiling=30000))
        for person in people:
            departed = person.employee_no == 'PER74-X'
            rates = [(date(2026, 1, 1), 8700)]
            if departed:
                rates += [(date(2026, 11, 16), 17400), (date(2026, 11, 29), 26100)]
            for day, amount in rates:
                db.add(SalaryProfile(employee_id=person.id, effective_from=day, monthly_salary=amount, status='active'))
            db.add(EmployeeInsurance(employee_id=person.id, policy_id=insurance.id, effective_from=date(2026, 1, 1),
                                     declared_base=10000, base_year=2026, status='active'))
            for month in (['2026-11', '2026-12'] if departed else ['2026-11']):
                db.add(PayrollTaxInput(employee_id=person.id, period=month, version=1, policy_id=tax.id, created_by=account.id,
                    reason='演示员工期初核对', parameters=dict(tax_method='resident_cumulative',
                        special_additional={key:'0' for key in SPECIAL_DEDUCTION_MONTHLY}, other_deduction='0',
                        opening={**{key:'0' for key in BALANCES}, 'months_paid':0})))
            day = FIRST if departed else date(2026, 11, 1)
            while day <= LAST:
                off = day in REST
                db.add(ShiftSchedule(employee_id=person.id, work_date=day, shift_id=rest.id if off else work.id, source='manual'))
                if not off:
                    for side, minute in [('punch_in', 540), ('punch_out', 1140 if departed and day in EXTRA else 1080)]:
                        external = f'{person.employee_no}-{day}-{side}'
                        db.add(PunchRecord(employee_id=person.id, work_date=day, punch_type=side, punch_minute=minute,
                            source_system='csv', external_id=external, content_hash=hashlib.sha256(external.encode()).hexdigest()))
                day += timedelta(days=1)
        for day, finish in FLEX.items():
            owner=people[0]
            db.add(ShiftSchedule(employee_id=owner.id,work_date=day,shift_id=flex.id,source='manual'))
            for side, minute in [('punch_in',630),('punch_out',finish)]:
                external=f'{owner.employee_no}-{day}-{side}'
                db.add(PunchRecord(employee_id=owner.id,work_date=day,punch_type=side,punch_minute=minute,
                    source_system='csv',external_id=external,content_hash=hashlib.sha256(external.encode()).hexdigest()))
        return dict(status='PASS', employees=[p.employee_no for p in people], scheme=scheme.name, original_accounts_used=False)


async def attendance():
    async with factory() as db, db.begin():
        await check_database(db)
        account = (await db.scalars(select(User).where(User.username == DATA['username']))).one()
        role = (await db.scalars(select(Role).where(Role.code == 'per74_calc'))).one()
        people = (await db.scalars(select(Employee).where(Employee.employee_no.in_(['PER74-A','PER74-X']))
                                   .order_by(Employee.employee_no))).all()
        assert len(people)==2 and account.employee_id==people[0].id and role.data_scope_type=='dept' and not role.is_super
        ids = [p.id for p in people]
        related = (await db.scalars(select(Employee.id).where(Employee.department_id==people[0].department_id))).all()
        assert set(related)==set(ids)
        user_id, role_id = account.id, role.id
        assert not await db.scalar(select(PayrollDetail.id).where(PayrollDetail.employee_id.in_(ids)))
        if not await db.scalar(select(UserRole.id).where(UserRole.user_id==user_id, UserRole.role_id==role_id)):
            db.add(UserRole(user_id=user_id, role_id=role_id))
    try:
        async with AsyncClient(base_url='http://127.0.0.1:8000', timeout=180) as c:
            r=await c.post('/api/v1/auth/login', json={'username':DATA['username'], 'password':DATA['password']})
            assert r.status_code==200, '合成员工登录未通过'
            c.headers['X-CSRF-Token'] = r.json()['csrf_token']
            # 仅在当前 API 容器的回环地址向同一服务送回这次合成登录的 Cookie。
            c.headers['Cookie'] = '; '.join(item.name + '=' + item.value for item in c.cookies.jar)
            try:
                for owner, first, last in [(ids[0],date(2026,11,1),LAST),(ids[1],FIRST,LAST),
                                           (ids[0],min(FLEX),max(FLEX))]:
                    r=await c.post('/api/v1/attendance/calculate', json={
                        'start_date':str(first), 'end_date':str(last), 'employee_ids':[owner]})
                    if r.status_code!=200:
                        raise ValueError(f'合成员工考勤重算 HTTP {r.status_code}（{r.json().get("error",{}).get("code")}）')
                    assert r.json()['computed_days']==(last-first).days+1
            finally:
                await c.post('/api/v1/auth/logout',json={})
    finally:
        async with factory() as db, db.begin():
            await check_database(db)
            await db.execute(delete(UserRole).where(UserRole.user_id==user_id, UserRole.role_id==role_id))
            a=await db.get(User,user_id)
            a.session_version+=1
    async with factory() as db:
        rows=(await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id.in_(ids)))).all()
        assert len(rows)==68 and all(not r.is_absent and not r.is_missing_punch for r in rows)
        assert all(not r.holiday_ot_minutes for r in rows)
        weekend=[r for r in rows if r.restday_ot_minutes]
        assert all(r.work_date.weekday()>=5 and r.restday_ot_minutes==480 for r in weekend)
        scheme=(await db.scalars(select(SalaryScheme).where(SalaryScheme.code==CODE))).one()
        income=(await db.scalars(select(SalaryItem).where(SalaryItem.scheme_id==scheme.id,SalaryItem.item_type=='income'))).all()
        assert {i.code:i.formula for i in income} == {'BASE':'ROUND(MONTHLY,2) - hourly_rate * absent_minutes / 60','OT':'workday_ot_pay'}
        expected=[]
        for employee,month,first,last,want_base,want_ot in [
            (people[0],'2026-11',date(2026,11,1),LAST,'8700.00','0.00'),
            (people[1],'2026-11',FIRST,date(2026,11,25),'11506.45','225.00'),
            (people[1],'2026-12',date(2026,11,26),date(2026,12,25),'3200.00','375.00')]:
            profiles=(await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id==employee.id))).all()
            basis=salary_basis(employee,profiles,[r for r in rows if r.employee_id==employee.id],first,last,pay_month=month)
            fields=apply_segments({'standard_workdays':Decimal('21.75'),'daily_work_hours':Decimal(8)},basis,explicit_period=True)
            base=fields.get('_fixed_tail_pay',fields['base_salary'])
            assert base==Decimal(want_base) and fields['workday_ot_pay']==Decimal(want_ot)
            expected.append({'employee_no':employee.employee_no,'month':month,'base':want_base,'workday_overtime':want_ot,
                             'gross':str(base+fields['workday_ot_pay'])})
        extra={r.work_date:r.workday_ot_minutes for r in rows if r.employee_id==ids[1] and r.workday_ot_minutes}
        assert extra==dict.fromkeys(EXTRA,60)
        assert not any(r.workday_ot_minutes for r in rows if r.employee_id==ids[0])
        flexible={str(r.work_date):[r.actual_minutes,r.late_minutes,r.early_leave_minutes] for r in rows
                  if r.employee_id==ids[0] and r.work_date in FLEX}
        assert flexible=={'2026-10-22':[480,30,0],'2026-10-23':[450,30,30]}
        return dict(status='PASS', daily_rows=len(rows), flexible_actual_late_early=flexible, confirmed_overtime_days=sorted(str(d) for d in extra),
                    weekend_records_with_rest_overtime=len(weekend), salary_input_check=expected,
                    no_missing_punches=True, new_account_final_role='本人', salary_tasks_created=False)


if __name__ == '__main__':
    print(json.dumps(asyncio.run(seed() if DATA['step']=='seed' else attendance()), ensure_ascii=False))
