"""培训发布和结束参保的真实等待收权反例；不改现有受测来源。"""
import asyncio
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete,select,text

from app.models.training import TrainingCourse
from app.models.insurance import SiPolicy,EmployeeInsurance
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer,wait_for_holder
from tests.rbac_client import patch_role


@pytest_asyncio.fixture
async def publish_insurance_writer(training_writer):
    s=training_writer;prefix='PI-'+uuid4().hex[:16]
    async with s.factory() as db:
        course=TrainingCourse(code=prefix,name='权限发布合成草稿课程',status='draft')
        policy=SiPolicy(code=prefix,name='权限参保合成政策',effective_from=date(2026,1,1),status='active')
        db.add_all([course,policy]);await db.flush()
        enrollment=EmployeeInsurance(employee_id=s.people[1],policy_id=policy.id,effective_from=date(2026,1,1),
            declared_base=Decimal('5000'),base_year=2026,status='active',remark='保留合成参保依据')
        db.add(enrollment);await db.commit()
        s.publish_course=course.id;s.insurance_policy=policy.id;s.insurance_enrollment=enrollment.id
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(EmployeeInsurance).where(EmployeeInsurance.id==s.insurance_enrollment))
            await db.execute(delete(SiPolicy).where(SiPolicy.id==s.insurance_policy))
            await db.execute(delete(TrainingCourse).where(TrainingCourse.id==s.publish_course));await db.commit()


async def original_state(s):
    async with s.factory() as db:
        values={}
        for cls,key in [(TrainingCourse,s.publish_course),(SiPolicy,s.insurance_policy),
            (EmployeeInsurance,s.insurance_enrollment),(Employee,s.people[1])]:
            row=await db.get(cls,key)
            values[cls.__tablename__]={column.name:deepcopy(getattr(row,column.name)) for column in cls.__table__.columns}
        return values


async def insurance_operator(s):
    response=await s.admin.get('/api/v1/rbac/roles');assert response.status_code==200
    previous=next(row['field_visibility'] for row in response.json() if row['id']==s.rid)
    response=await patch_role(s.admin,s.rid,dict(permission_codes=['insurance:read','insurance:write'],
        field_visibility={'insurance:view_base':{'insurance':'visible'}},expected_field_visibility=previous,
        data_scope_type='company'))
    assert response.status_code==200
    actor,response=await s.login();assert response.status_code==200
    return actor


@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['course_publish','insurance_close'])
@pytest.mark.parametrize('change',['none','permission'])
async def test_publish_and_insurance_close_waiting_permission_change(publish_insurance_writer,operation,change):
    s=publish_insurance_writer
    if operation=='course_publish':
        actor=s.worker;cls,key=TrainingCourse,s.publish_course
        path=f'/api/v1/training/courses/{key}/publish';remaining_permission='training:read'
    else:
        actor=await insurance_operator(s);cls,key=EmployeeInsurance,s.insurance_enrollment
        path=f'/api/v1/insurance/enrollments/{key}/close?effective_to=2026-12-31';remaining_permission='insurance:read'
    before=await original_state(s)
    holder=s.factory();await holder.begin()
    await holder.execute(select(cls.id).where(cls.id==key).with_for_update())
    pid=await holder.scalar(text('SELECT pg_backend_pid()'))
    pending=asyncio.create_task(actor.post(path,json={}))
    try:
        await wait_for_holder(s,pid,pending)
        if change=='permission':
            response=await patch_role(s.admin,s.rid,dict(permission_codes=[remaining_permission]))
            assert response.status_code==200
    finally:
        await holder.rollback();await holder.close()
        response=await asyncio.wait_for(pending,30)
    after=await original_state(s)
    print(json.dumps(dict(proof='TRAINING_PUBLISH_INSURANCE_WAIT_ACCESS',operation=operation,change=change,
        status=response.status_code,original_records_unchanged=after==before)))
    assert response.status_code==(200 if change=='none' else 401)
    if change=='permission':
        assert after==before
    else:
        expected=deepcopy(before)
        if operation=='course_publish':expected['training_course']['status']='published'
        else:expected['employee_insurance']['effective_to']=date(2026,12,31)
        expected[cls.__tablename__]['updated_at']=after[cls.__tablename__]['updated_at']
        assert after==expected
