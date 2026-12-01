"""只在新版隔离实操库新增合成假别、排班、额度与审批人。调用方先核验候选容器。"""
import asyncio
import json
import sys
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from sqlalchemy import select, text, func
from app.core.db import get_sessionmaker
from app.core.security import hash_password
from app.models.system import User, Employee, Role, UserRole, Permission, RolePermission
from app.models.attendance import AttendanceShift, ShiftSchedule, LeaveQuota, LeaveType
from app.models.approval import FlowTemplate, FlowTemplateVersion
from app.services.attendance_locks import protect
from app.services.approval_template import validate_definition
from app.api.flow import _sync_node_defs
from app.services.personal_leave_types import catalog

kind_key='proof_safari_0073'
async def main():
    secrets=json.loads(sys.stdin.readline())
    make=get_sessionmaker()
    async with make() as db, db.begin():
        assert await db.scalar(text('SELECT version_num FROM alembic_version'))=='0073_leave_proof_original'
        emp=await db.scalar(select(Employee).join(User,User.employee_id==Employee.id).where(User.username=='E002'))
        assert emp.status in ('active','probation')
        assert not await db.scalar(select(LeaveType.id).where(LeaveType.key==kind_key))
        tpl=await db.scalar(select(FlowTemplate).where(FlowTemplate.business_type=='leave').with_for_update())
        assert tpl is None or tpl.status!='published'
        portal=await db.scalar(select(Permission).where(Permission.code=='portal:access'))
        assert portal
        new={}
        for tag, label, number in [('reviewer','证明审批人','SAFARI73-R'),('sample','证明样例员工','SAFARI73-S')]:
            credential=secrets[tag]
            assert not await db.scalar(select(User.id).where(User.username==credential['username']))
            role=Role(code='proof_safari_'+tag,name='实操'+label,data_scope_type='self',
                      field_visibility={'flow:view_other_sensitive':{'approval':'visible'}} if tag=='reviewer' else {})
            person=Employee(employee_no=number,name='实操'+label,status='active',department_id=emp.department_id,
                            hire_date=datetime(2026,1,1,tzinfo=timezone.utc))
            db.add_all([role,person])
            await db.flush()
            u=User(username=credential['username'],password_hash=hash_password(credential['password']),
                   employee_id=person.id,display_name=person.name,status='active',must_change_password=False)
            db.add(u)
            await db.flush()
            db.add_all([UserRole(user_id=u.id,role_id=role.id),RolePermission(role_id=role.id,permission_id=portal.id)])
            new[tag]=u
        definition={'nodes':[{'id':'proof_review','type':'approval','name':'证明审批人核对',
                              'approver_rule':{'type':'specified_user','user_ids':[new['reviewer'].id]},
                              'need_all_or':'any'},{'id':'end','type':'end','name':'完成'}],
                    'config':{'auto_pass_same_person':False,'auto_pass_approved':False,'reject_strategy':'to_applicant'}}
        assert not validate_definition(definition)
        if tpl is None:
            tpl=FlowTemplate(name='请假审批（独立实操）',business_type='leave',status='draft')
            db.add(tpl)
            await db.flush()
        vnum=await db.scalar(select(func.max(FlowTemplateVersion.version)).where(FlowTemplateVersion.template_id==tpl.id))
        version=FlowTemplateVersion(template_id=tpl.id,version=(vnum or 0)+1,definition=definition,variables=[],
                                    published=True,published_at=datetime.now(timezone.utc))
        db.add(version)
        await db.flush()
        await _sync_node_defs(db,version.id,definition)
        tpl.current_version_id=version.id
        tpl.status='published'
        kind=LeaveType(key=kind_key,name='证明实操假',paid=True,unit='hour',min_unit='hour',count_mode='workday',
                       balance_unit='hour',balance_step=Decimal('0.5'),require_proof=True,quota_calc_mode='fixed',
                       quota_mode='annual',annual_quota=Decimal('3'),status='active')
        shift=AttendanceShift(code='proof_safari_0073',name='证明实操日班',start_minute=540,end_minute=1080,
                              break_start_minute=720,break_end_minute=780,standard_minutes=480,shift_kind='fixed')
        db.add_all([kind,shift])
        await db.flush()
        # 优先使用已有、可证明覆盖示例时间的工作班；其余仅给未排班日补合成工作班。
        for first in (date(2026,12,7),date(2026,12,14),date(2026,12,21),date(2026,12,28),
                      date(2027,1,11),date(2027,1,18),date(2027,2,22),date(2027,3,1)):
            dates=[first+timedelta(days=i) for i in range(4)]
            existing=dict((await db.execute(select(ShiftSchedule.work_date,AttendanceShift)
                          .join(AttendanceShift,AttendanceShift.id==ShiftSchedule.shift_id)
                          .where(ShiftSchedule.employee_id==emp.id,ShiftSchedule.work_date.in_(dates)))).all())
            if all(sh.status=='active' and not sh.crosses_midnight and sh.shift_kind=='fixed' and
                   not sh.segments_json and sh.start_minute<=540 and sh.end_minute>=570 and
                   (sh.break_start_minute is None or sh.break_end_minute<=540 or sh.break_start_minute>=570)
                   for day,sh in existing.items() if day in dates[1:]):
                break
        else: raise ValueError('现有排班没有适合本次09:00至09:30的日期')
        owners=(emp.id,new['sample'].employee_id)
        await protect(db,owners,dates[0],dates[-1],neighbors=True)
        for owner in owners:
            for day in dates:
                if owner==emp.id and day in existing:
                    continue
                db.add(ShiftSchedule(employee_id=owner,work_date=day,shift_id=shift.id,source='manual'))
            db.add(LeaveQuota(employee_id=owner,leave_type=kind_key,year=dates[1].year,granted_days=Decimal('3'),
                              source='manual',remark='服务器独立站点合成测试额度'))
        await db.flush()
        visible=next(i for i in (await catalog(db,emp.id,dates[1]))['items'] if i['key']==kind_key)
        assert visible['require_proof'] and visible['balance_unit']=='hour' and Decimal(visible['remaining_amount'])==24
        return dict(status='PASS',kind_key=kind_key,kind_name=kind.name,employee='E002',reviewer=new['reviewer'].username,
                    days=[x.isoformat() for x in dates[1:]],start_time='09:00',end_time='09:30',
                    quota_hours=24,scheduled_days=len(dates),original_accounts_modified=False)
print(json.dumps(asyncio.run(main()),ensure_ascii=False))
