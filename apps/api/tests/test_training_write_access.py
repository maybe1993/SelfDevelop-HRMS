"""培训代报名和成绩维护的真实角色及等待收权检查；只在服务器隔离库运行。"""
import asyncio
from datetime import date,datetime,timedelta,timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete,select,text

from app.models.system import Department,Employee,User
from app.models.training import TrainingCourse,TrainingPlan,TrainingEnrollment
from tests.test_hs02_sessions import accounts
from tests.rbac_client import patch_role,patch_user


@pytest_asyncio.fixture
async def training_writer(accounts):
    s=accounts;s.admin,r=await s.login(is_admin=True);assert r.status_code==200
    prefix='TP-'+uuid4().hex[:12]
    async with s.factory() as db:
        departments=[Department(code=prefix+suffix,name='培训权限合成部门'+suffix,status='active',level=1) for suffix in ['A','B']]
        db.add_all(departments);await db.flush()
        people=[Employee(employee_no=prefix+str(i),name='培训权限合成员工'+str(i),department_id=departments[0 if i<2 else 1].id,
            status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc)) for i in range(3)]
        course=TrainingCourse(code=prefix,name='培训权限合成课程',status='published')
        db.add_all([*people,course]);await db.flush()
        plan=TrainingPlan(course_id=course.id,title='培训权限合成计划',training_date=date.today()+timedelta(days=30),capacity=20,status='published')
        db.add(plan);await db.flush()
        entries=[TrainingEnrollment(plan_id=plan.id,employee_id=people[i].id,status='enrolled') for i in [0,2]]
        db.add_all(entries);await db.flush()
        user=await db.get(User,s.uid);user.employee_id=people[0].id
        await db.commit()
        s.people=[p.id for p in people];s.departments=[d.id for d in departments];s.course=course.id;s.plan=plan.id
        s.entry=entries[0].id;s.foreign_entry=entries[1].id
    try:
        s.worker=await login_role(s,['training:read','training:write','portal:access'])
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.plan_id==s.plan))
            await db.execute(delete(TrainingPlan).where(TrainingPlan.id==s.plan))
            await db.execute(delete(TrainingCourse).where(TrainingCourse.id==s.course))
            user=await db.get(User,s.uid);user.employee_id=None
            await db.flush()
            await db.execute(delete(Employee).where(Employee.id.in_(s.people)))
            await db.execute(delete(Department).where(Department.id.in_(s.departments)))
            await db.commit()


async def login_role(s,permissions,scope='company'):
    r=await patch_role(s.admin,s.rid,dict(permission_codes=permissions,data_scope_type=scope));assert r.status_code==200
    worker,r=await s.login();assert r.status_code==200
    return worker


async def snapshot(s):
    async with s.factory() as db:
        rows=(await db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.plan_id==s.plan).order_by(TrainingEnrollment.id))).all()
        return [(e.id,e.employee_id,e.status,e.score) for e in rows]


def enroll_path(s,employee=None):return f'/api/v1/training/plans/{s.plan}/enroll?employee_id={employee or s.people[1]}'
def record_path(s,entry=None):return f'/api/v1/training/enrollments/{entry or s.entry}/record?status=completed&score=89'


@pytest.mark.asyncio
@pytest.mark.parametrize('target',['own','other','unknown'])
async def test_training_readonly_cannot_write_management_enrollment(training_writer,target):
    s=training_writer;reader=await login_role(s,['training:read']);before=await snapshot(s)
    assert (await reader.get(f'/api/v1/training/plans/{s.plan}/enrollments')).status_code==200
    employee={'own':s.people[0],'other':s.people[1],'unknown':999999999}[target]
    result=await reader.post(enroll_path(s,employee),json={})
    assert result.status_code==403
    assert await snapshot(s)==before


@pytest.mark.asyncio
async def test_training_writer_scope_and_result_access_remain_separate_from_read(training_writer):
    s=training_writer;reader=await login_role(s,['training:read']);before=await snapshot(s)
    assert (await reader.post(record_path(s),json={})).status_code==403
    assert await snapshot(s)==before
    writer=await login_role(s,['training:read','training:write'],'self')
    for target in [s.foreign_entry,999999999]:assert (await writer.post(record_path(s,target),json={})).status_code==404
    for target in [s.people[2],999999999]:assert (await writer.post(enroll_path(s,target),json={})).status_code==404
    assert (await writer.post(record_path(s),json={})).status_code==200
    writer=await login_role(s,['training:write'])
    result=await writer.post(enroll_path(s),json={});assert result.status_code==201
    assert (await writer.post(enroll_path(s),json={})).json()['idempotent']


@pytest.mark.asyncio
async def test_portal_enrollment_uses_own_employee_and_does_not_grant_management_write(training_writer):
    s=training_writer
    async with s.factory() as db:
        await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.id==s.entry));await db.commit()
    worker=await login_role(s,['portal:access'])
    assert (await worker.post(enroll_path(s),json={})).status_code==403
    own=await worker.post(f'/api/v1/my/training/catalog/{s.plan}/self-enroll?employee_id={s.people[1]}',json={'employee_id':s.people[1]})
    assert own.status_code==201
    async with s.factory() as db:
        saved=await db.get(TrainingEnrollment,own.json()['enrollment_id']);assert saved.employee_id==s.people[0]
    assert (await worker.post(f'/api/v1/my/training/catalog/{s.plan}/self-enroll',json={})).json()['idempotent']


async def wait_for_holder(s,pid,pending):
    for _ in range(600):
        async with s.factory() as db:
            waiting=await db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND :holder=ANY(pg_blocking_pids(pid))"),{'holder':pid})
        if waiting:
            assert not pending.done()
            return
        await asyncio.sleep(.025)
    raise AssertionError('请求未实际等待独立事务，不能作为等待时收权证据')


@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['enroll','record'])
@pytest.mark.parametrize('change',['none','permission','scope','disabled'])
async def test_training_waiting_writes_recheck_current_role_and_user(training_writer,operation,change):
    s=training_writer;before=await snapshot(s)
    blocker=s.factory();await blocker.begin()
    if operation=='record':await blocker.execute(select(TrainingEnrollment.id).where(TrainingEnrollment.id==s.entry).with_for_update())
    else:await blocker.execute(select(Employee.id).where(Employee.id==s.people[1]).with_for_update())
    pid=await blocker.scalar(text('SELECT pg_backend_pid()'))
    pending=asyncio.create_task(s.worker.post(record_path(s) if operation=='record' else enroll_path(s),json={}))
    try:
        await wait_for_holder(s,pid,pending)
        if change=='permission':
            r=await patch_role(s.admin,s.rid,dict(permission_codes=['training:read']))
        elif change=='scope':
            r=await patch_role(s.admin,s.rid,dict(data_scope_type='self'))
        elif change=='disabled':
            r=await patch_user(s.admin,s.uid,dict(status='disabled'))
        else:r=None
        if r is not None:assert r.status_code==200
    finally:
        await blocker.rollback();await blocker.close()
        response=await asyncio.wait_for(pending,30)
    assert response.status_code==((200 if operation=='record' else 201) if change=='none' else 401)
    after=await snapshot(s)
    if change!='none':assert after==before
    elif operation=='record':assert next(v for v in after if v[0]==s.entry)[2:]==('completed',89)
    else:assert len(after)==len(before)+1 and any(v[1]==s.people[1] for v in after)
